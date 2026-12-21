# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind a direct sender to the main process of an owner-launched client."""
from pathlib import Path

from .services import OwnedUnit
from .worker_origin import node, observe


class OuterClientUnit(OwnedUnit):
    """Placement primitive only. The owner selects the program and arguments."""

    def __init__(self, activation, program):
        self.activation = activation
        files = activation.outer.files
        network = files.network
        if network.role != 'outer' or activation.unit.files is not files:
            raise ValueError('Outer clients require a captured activation bus')
        super().__init__(network.store, network.spec, 'outer-client', network.spec.uid,
                         network.command, network=network.identity, declared_program=program)
        self.gid = files.plan.gid
        self.caller = None
        self.resolver = self.bus_socket = None

    @classmethod
    def for_removal(cls, network, proof):
        from .services import NativeProcess, UnitIdentity, host_controller
        from .worker_unit import restore_process
        caller = proof['caller']
        obj = cls.__new__(cls)
        obj.store, obj.spec = network.store, network.spec
        obj.role, obj.uid = 'outer-client', network.spec.uid
        obj.name = 'karyo-outer-client-' + network.spec.token + '.service'
        obj.host_guard, obj.process = host_controller, NativeProcess()
        obj.network, obj.command = network.identity, network.command
        obj.identity = UnitIdentity(proof['invocation'], caller['pid'], caller['cgroup'], caller['start'])
        obj.executable = tuple(caller['executable'])
        return restore_process(obj, dict(caller, invocation=proof['invocation']),
                               caller['mount'], caller['cgroup_node'])

    def launch(self, arguments, *, display=None):
        properties = self.activation.client_properties()
        if display is not None:
            import re
            if re.fullmatch('wayland-[0-9]{1,6}', display) is None:
                raise ValueError('Expected a local compositor socket')
            runtime = '/run/user/' + str(self.uid)
            environment = (' XDG_RUNTIME_DIR=' + runtime + ' XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=Karyo'
                           + ' WAYLAND_DISPLAY=' + display + ' DBUS_SESSION_BUS_ADDRESS=unix:path='
                           + runtime + '/bus')
            properties = tuple(value + environment if value.startswith('Environment=') else value
                               for value in properties)
        self.start(('User=' + str(self.uid), 'Group=' + str(self.gid),
                    'UMask=0077', 'PrivateTmp=yes', *properties), *arguments)
        self.caller = observe(self.identity.pid, self.uid)
        self.resolver = node(self.activation.outer.files.plan.runtime_paths[0])
        self.bus_socket = tuple(self.activation.proof['socket'])
        self.verify_view()
        return self

    def verify_view(self):
        self.verify()
        self.activation.verify()
        self.activation.outer.services.verify()
        process = observe(self.identity.pid, self.uid)
        root = Path('/proc', str(self.identity.pid), 'root')
        if (process != self.caller or process.gid != self.gid
                or process.network != self.network or process.user != node('/proc/1/ns/user')
                or process.executable != self.executable or process.start != self.identity.start
                or process.cgroup != self.identity.cgroup
                or node(root / 'run/systemd/resolve') != self.resolver
                or node(self.activation.outer.files.plan.runtime_paths[0]) != self.resolver
                or node(root / 'run/dbus/system_bus_socket') != self.bus_socket
                or tuple(self.activation.proof['socket']) != self.bus_socket):
            raise PermissionError('The outer client service view changed')

    def check_sender(self, origin):
        # A child process may inherit the mounted socket and the same UID.
        # Neither the executable nor membership in the carrier group suffices.
        if self.caller is None or origin.verify() != self.caller:
            raise PermissionError('Only the captured outer client may request activation')
        self.verify_view()
        if origin.verify() != self.caller:
            raise PermissionError('The outer activation sender changed')
        return self.caller
