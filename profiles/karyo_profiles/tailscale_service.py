# SPDX-License-Identifier: GPL-3.0-or-later
"""An unchanged stock daemon in one already captured network/resolver view.

This resource primitive does not authorize or allocate a workspace, register a
GUI client, or enable automatic startup. Those operations belong to the desktop
owner's durable lifecycle. Stock Tailscale retains its own LocalAPI protocol.
"""
import json
import os
from pathlib import Path
import socket
import stat
import struct
import time

from .provider_state import ProviderState, STATE_ROOT
from .services import OwnedUnit, ServiceError, ServiceRetained, program_identity
from .storage import trusted_directory


class TailscaleUnit(OwnedUnit):
    def stop_seconds(self):
        return 15


class TailscaleScope:
    runtime_mode = 0o750

    def __init__(self, dns, *, state_root=STATE_ROOT):
        self.dns, self.files = dns, dns.files
        self.network = self.files.network
        self.state = ProviderState(self.files, 'tailscale', state_root)
        self.runtime = 'karyo-tailscale-' + self.network.spec.token
        self.directory = Path('/run') / self.runtime
        self.socket = self.directory / 'tailscaled.sock'
        self.data = self.state.path / 'data'
        self.socket_identity = None
        self.unit = TailscaleUnit(self.network.store, self.network.spec, 'tailscale', 0,
                                 self.network.command, network=self.network.identity)

    def properties(self):
        plan = self.files.plan
        return (
            'User=root', 'Group=' + str(plan.gid),
            'NetworkNamespacePath=' + self.network.path,
            'RuntimeDirectory=' + self.runtime, f'RuntimeDirectoryMode={self.runtime_mode:04o}', 'UMask=0077',
            'Environment=DBUS_SYSTEM_BUS_ADDRESS=' + plan.bus_address,
            'BindReadOnlyPaths=/run/' + plan.runtime_name + ':/run/systemd/resolve '
                '/run/' + plan.bus_name + '/bus:/run/dbus/system_bus_socket',
            'ReadWritePaths=' + str(self.state.path) + ' ' + str(self.directory),
            'InaccessiblePaths=-/run/systemd/private -/run/tailscale -/var/lib/tailscale '
                '-/run/NetworkManager -/run/nscd/socket -/run/avahi-daemon/socket',
            'ProtectSystem=strict', 'ProtectHome=yes', 'PrivateTmp=yes', 'NoNewPrivileges=yes',
            'CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW',
            'RestrictAddressFamilies=AF_UNIX AF_NETLINK AF_INET AF_INET6',
            'DevicePolicy=closed', 'DeviceAllow=/dev/net/tun rw',
        )

    def arguments(self):
        return ('--statedir=' + str(self.data),
                '--state=' + str(self.data / 'tailscaled.state'),
                '--socket=' + str(self.socket), '--tun=tailscale0', '--port=0')

    def preflight(self):
        self.network.verify(); self.dns.services.verify()
        if self.network.contents != 'tunnel':
            raise ServiceError('The desktop owner must delegate its namespace-local tunnel first')
        if set(self.network._inventory(inside=True)) - {'lo', 'eth0'}:
            raise ServiceError('Disconnect the existing workspace VPN before starting another')
        program_identity('/usr/sbin/tailscaled'); program_identity('/usr/bin/tailscale')

    def prepare_state(self):
        self.preflight()
        self.state.prepare()
        directory = trusted_directory(self.data, create=True)
        try: os.fchmod(directory, 0o700)
        finally: os.close(directory)

    def start(self):
        self.prepare_state()
        self.start_prepared()
        self.configure_operator()
        return self

    def start_prepared(self):
        self.preflight(); self.state.verify()
        self.unit.start(self.properties(), *self.arguments())
        deadline = time.monotonic() + 10
        while True:
            self.unit.verify()
            try:
                self.capture_socket()
                self.status()
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if time.monotonic() >= deadline: raise ServiceRetained(self.unit)
                time.sleep(.05)
        self.verify()

    def capture_socket(self):
        parent = trusted_directory(self.directory)
        try:
            info = os.fstat(parent)
            if info.st_gid != self.files.plan.gid or stat.S_IMODE(info.st_mode) != self.runtime_mode:
                raise ServiceRetained(self.unit)
            info = os.stat(self.socket.name, dir_fd=parent, follow_symlinks=False)
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1:
                raise ServiceRetained(self.unit)
            identity = info.st_dev, info.st_ino
            if self.socket_identity is not None and identity != self.socket_identity:
                raise ServiceRetained(self.unit)
            self.socket_identity = identity
        finally: os.close(parent)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC) as connection:
            connection.settimeout(2)
            connection.connect(str(self.socket))
            peer = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if peer != (self.unit.identity.pid, 0, self.files.plan.gid):
                raise ServiceRetained(self.unit)

    def verify(self):
        self.state.verify(); self.dns.services.verify_with(self.unit)
        self.capture_socket()
        root = Path('/proc', str(self.unit.identity.pid), 'root')
        objects = ((root/'run/systemd/resolve', self.files.plan.runtime_paths[0]),
                   (root/'run/dbus/system_bus_socket', self.files.plan.bus_address.removeprefix('unix:path=')))
        for actual, expected in objects:
            left, right = os.stat(actual), os.stat(expected)
            if (left.st_dev, left.st_ino) != (right.st_dev, right.st_ino):
                raise ServiceRetained(self.unit)
        self.unit.verify()

    def cli(self, *arguments):
        self.unit.verify(); self.capture_socket()
        value = self.network.command.run('/usr/bin/tailscale', '--socket=' + str(self.socket), *arguments)
        self.unit.verify(); self.capture_socket()
        return value

    def status(self):
        value = json.loads(self.cli('status', '--json'))
        if not isinstance(value, dict) or not isinstance(value.get('BackendState'), str):
            raise ServiceError('The stock daemon did not return a LocalAPI status')
        return value

    def configure_operator(self):
        # Standard LocalAPI authorization, scoped to this daemon's own state.
        # A normal desktop client then uses its real UID without sudo or a
        # modified upstream binary. Durable owners acknowledge the unit first.
        self.verify()
        self.cli('set', '--operator=' + self.state.account.name)
        self.verify()

    def close(self):
        self.state.verify(); self.dns.services.verify()
        self.unit.close()
        if self.directory.exists(): raise ServiceRetained(self.unit)
        self.release_handles()

    def release_handles(self):
        if self.unit.pidfd is not None:
            self.unit.process.close(self.unit.pidfd)
            self.unit.pidfd = None
        self.state.release_handles()
