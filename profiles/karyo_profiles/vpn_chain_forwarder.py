# SPDX-License-Identifier: GPL-3.0-or-later
"""Supervise the loopback DNS forwarder in one captured application domain."""
from contextlib import contextmanager
import os
from pathlib import Path
import time
from uuid import uuid4

from .services import OwnedUnit, ServiceError, ServiceRetained
from .storage import trusted_directory
from .vpn_chain_dns import ChainDNS
from .vpn_chain_uplink import ApplicationNetwork


@contextmanager
def _zone_input(network, view):
    # The manager copies this root-only file to a private per-unit credential.
    # No peer inventory in the command line, journal or client resolver file.
    if type(view) is not ChainDNS:
        raise ValueError('Missing application DNS view')
    data = view.configuration()
    if len(data) > 1024 * 1024:
        raise ValueError('Application DNS exceeds the service credential limit')
    folder = network.store.runtime
    directory = trusted_directory(folder)
    name = 'zone-' + uuid4().hex
    try:
        fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_CLOEXEC | os.O_NOFOLLOW,
                     0o400, dir_fd=directory)
        with os.fdopen(fd, 'wb') as stream:
            try:
                stream.write(data)
                stream.flush()
                yield str(folder / name)
            finally:
                current = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if not os.path.samestat(current, os.fstat(stream.fileno())):
                    raise ServiceError('The temporary DNS input was replaced')
                os.unlink(name, dir_fd=directory)
    finally:
        os.close(directory)


def _listeners(pid):
    """Match both listening socket inodes to the captured service process."""
    base = Path('/proc', str(pid))
    owned = set()
    for fd in (base / 'fd').iterdir():
        try:
            owned.add(os.readlink(fd))
        except FileNotFoundError:
            continue
    for protocol, state in (('tcp', '0A'), ('udp', '07')):
        sockets = []
        with (base / 'net' / protocol).open() as stream:
            next(stream)
            for line in stream:
                row = line.split()
                if row[3] == state and row[1] == '0100007F:0035':
                    sockets.append('socket:[' + row[9] + ']')
        if len(sockets) != 1 or sockets[0] not in owned:
            return False
    return True


class ForwarderUnit(OwnedUnit):
    def __init__(self, files):
        network = files.network
        if not isinstance(network, ApplicationNetwork) or files.plan.service_view != 'chain-applications':
            raise ServiceError('A DNS forwarder requires an isolated application network')
        super().__init__(network.store, network.spec, 'dns-forwarder', files.plan.service_uid,
                         network.command, network=network.identity)
        self.files = files
        self._input = None

    def properties(self, values):
        # Extend only this unit. The config source is never caller selected.
        ordinary = super().properties(values)
        if self._input is None:
            raise ServiceError('Missing private zone input')
        return (*ordinary, 'LoadCredential=zone:' + self._input, 'StandardError=null')

    def launch(self, view):
        self.guard()
        self.files.verify()
        network = self.files.network
        network.check_admission()
        options = ('User=systemd-resolve', 'Group=' + str(self.files.plan.gid),
                   'NetworkNamespacePath=' + network.path,
                   'AmbientCapabilities=CAP_NET_BIND_SERVICE',
                   'CapabilityBoundingSet=CAP_NET_BIND_SERVICE',
                   'NoNewPrivileges=yes', 'PrivateTmp=yes', 'PrivateDevices=yes',
                   'ProtectSystem=strict', 'ProtectHome=yes', 'UMask=0077')
        with _zone_input(network, view) as source:
            self._input = source
            try:
                self.start(options, '--keep-in-foreground', '--pid-file=', '--log-facility=-',
                           '--conf-file=/run/credentials/' + self.name + '/zone')
            finally:
                self._input = None
        return self

    def ready(self):
        deadline = time.monotonic() + 5
        while True:
            self.verify()
            if _listeners(self.identity.pid):
                self.verify()
                return
            if time.monotonic() >= deadline:
                raise ServiceRetained(self)
            time.sleep(.05)
