# SPDX-License-Identifier: GPL-3.0-or-later
"""One private application-to-owner activation bus per protected workspace."""
import os
from pathlib import Path
import socket
import stat
import struct
import time

from .journal import JournalRetained
from .journal_dns import restore_unit, unit_receipt
from .journal_host_bus import validate_host_bus
from .services import OwnedUnit
from .vpn_chain_uplink import TransportNetwork


NAME = 'org.karyo.DesktopWorkers1'
PATH = '/org/karyo/DesktopWorkers1'


def validate_activation(record):
    value = record['activation_bus']
    validate_host_bus(value)
    outer = record.get('outer_dns')
    if (outer is None or outer['pending'] is not None or outer['resolver'] is None
            or {'session', 'chain_dns', 'host_bus'} & record.keys() and value['pending'] is not None):
        raise ValueError('Missing captured outer network or unfinished activation bus')
    unit = value['unit']
    if unit is None:
        return
    if unit['namespace'] != record['vpn_chain']['proof']['domains']['outer']:
        raise ValueError('Activation bus outside the outer network')
    for key in ('dns', 'outer_dns', 'inner_dns'):
        for component in ('bus', 'resolver'):
            other = record.get(key, {}).get(component)
            if other and (unit['pid'] == other['pid'] or unit['runtime'][0] in other['runtime']):
                raise ValueError('Activation bus shares a resolver process or directory')
    inner = record.get('inner_service', {}).get('unit')
    if inner and (unit['pid'] == inner['pid'] or unit['runtime'][0] in inner['runtime']):
        raise ValueError('Activation bus shares an inner service resource')
    if unit['runtime'][0] == value['socket']:
        raise ValueError('Activation bus socket cannot be a directory')


class ActivationUnit(OwnedUnit):
    def __init__(self, files):
        network = files.network
        if not isinstance(network, TransportNetwork) or network.role != 'outer':
            raise ValueError('Only the outer transport can host the activation bus')
        super().__init__(network.store, network.spec, 'activation-bus', 0,
                         network.command, network=network.identity)
        self.files = files
        self.directory = Path('/run', self.name.removesuffix('.service'))
        self.socket = self.directory / 'bus'
        self.address = 'unix:path=' + str(self.socket)

    def policy(self):
        # The GUI sees only the socket mounted in its own service view.
        # The host, resolver and application buses retain their own policies.
        methods = ''.join(
            f'<allow send_destination="{NAME}" send_interface="{NAME}" '
            f'send_path="{PATH}" send_member="{member}"/>'
            for member in ('Activate', 'Cancel', 'Release', 'ReportCarrier'))
        return (
            f'<busconfig><type>system</type><listen>{self.address}</listen>'
            '<auth>EXTERNAL</auth><policy context="default"><deny user="*"/>'
            f'<allow user="root"/><allow user="{self.spec.uid}"/>'
            '<deny own="*"/><deny send_destination="*"/><allow receive_sender="*"/>'
            '<allow send_destination="org.freedesktop.DBus"/></policy>'
            f'<policy user="root"><allow own="{NAME}"/><allow send_destination="*"/></policy>'
            f'<policy user="{self.spec.uid}">{methods}</policy></busconfig>')

    def properties(self, values):
        return (*super().properties(values), 'SetCredential=policy:' + self.policy())

    def launch(self):
        self.guard()
        self.files.network.check_admission()
        if os.path.lexists(self.directory):
            raise JournalRetained('An activation directory already exists')
        self.start(('User=root', 'Group=root', 'RuntimeDirectory=' + self.directory.name,
                    'RuntimeDirectoryMode=0700', 'NoNewPrivileges=yes', 'PrivateTmp=yes',
                    'NetworkNamespacePath=' + self.files.network.path,
                    'PrivateDevices=yes', 'ProtectSystem=strict', 'ProtectHome=yes',
                    'CapabilityBoundingSet=', 'RestrictAddressFamilies=AF_UNIX'),
                   '--nofork', '--nopidfile', '--nosyslog',
                   '--config-file=/run/credentials/' + self.name + '/policy')

    def socket_identity(self):
        info = self.socket.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid or info.st_gid or info.st_nlink != 1:
            raise JournalRetained('Unexpected activation socket')
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(1)
            probe.connect(str(self.socket))
            pid, uid, gid = struct.unpack('3i', probe.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if (pid, uid, gid) != (self.identity.pid, 0, 0):
                raise JournalRetained('The activation listener changed')
        return [info.st_dev, info.st_ino]


class ActivationBus:
    def __init__(self, outer):
        self.outer = outer
        self.unit = ActivationUnit(outer.files)
        self.proof = None

    def snapshot(self):
        proof = unit_receipt(self.outer.files, 'activation', self.unit)
        return dict(pending=None, unit=proof, socket=self.unit.socket_identity())

    @classmethod
    def start(cls, outer):
        bus = cls(outer)
        journal = outer.journal
        before = journal.record(outer.token)
        if {'activation_bus', 'chain_dns', 'host_bus', 'session'} & before.keys() or outer.key != 'outer_dns':
            raise JournalRetained('Activation bus must precede the login')
        pending = dict(before, activation_bus=dict(pending='start', unit=None, socket=None))
        journal.change(before, pending)
        try:
            bus.unit.launch()
            deadline = time.monotonic() + 5
            while not os.path.lexists(bus.unit.socket):
                if time.monotonic() >= deadline or bus.unit.process.exited(bus.unit.pidfd):
                    raise JournalRetained('Activation bus did not start')
                time.sleep(.02)
            bus.proof = bus.snapshot()
            journal.change(pending, dict(before, activation_bus=bus.proof))
            return bus
        except BaseException:
            bus.release_handles()
            raise

    def verify(self):
        self.outer.files.network.check_admission()
        current = self.outer.journal.record(self.outer.token)['activation_bus']
        if current != self.proof or self.proof != self.snapshot():
            raise JournalRetained('The activation bus changed')

    def client_properties(self):
        """For the owner's fixed outer application unit only."""
        self.verify()
        files = self.outer.files
        self.outer.services.verify()
        return ('NetworkNamespacePath=' + files.network.path,
                'Environment=DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/dbus/system_bus_socket',
                'BindReadOnlyPaths=' + str(self.unit.socket) + ':/run/dbus/system_bus_socket '
                + files.plan.runtime_paths[0] + ':/run/systemd/resolve',
                'InaccessiblePaths=-/run/nscd/socket -/run/avahi-daemon/socket',
                'NoNewPrivileges=yes', 'CapabilityBoundingSet=')

    @classmethod
    def restore(cls, outer):
        if not outer.files.network.owner.retired:
            raise JournalRetained('Only a quarantined workspace can recover its activation bus')
        bus = cls(outer)
        bus.proof = outer.journal.record(outer.token)['activation_bus']
        if bus.proof['pending'] == 'start':
            raise JournalRetained('Unacknowledged activation bus needs review')
        restore_unit(outer.files, 'activation', bus.unit, bus.proof['unit'], removing=True)
        return bus

    def close(self):
        journal = self.outer.journal
        before = journal.record(self.outer.token)
        if ('session' in before or not self.outer.files.network.owner.retired
                or before['activation_bus'] != self.proof
                or not self.unit.closed and self.snapshot() != dict(self.proof, pending=None)):
            raise JournalRetained('Cannot retire a changed or in-use activation bus')
        closing = dict(before, activation_bus=dict(self.proof, pending='stop'))
        if before != closing:
            journal.change(before, closing)
        self.unit.close()
        if self.unit.cgroup_pids() or os.path.lexists(self.unit.directory) or os.path.lexists('/run/credentials/' + self.unit.name):
            raise JournalRetained('Activation bus resources remain')
        after = dict(closing)
        del after['activation_bus']
        journal.change(closing, after)

    def release_handles(self):
        if self.unit.pidfd is not None:
            self.unit.process.close(self.unit.pidfd)
            self.unit.pidfd = None
