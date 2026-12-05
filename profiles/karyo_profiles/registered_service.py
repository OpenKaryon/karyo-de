# SPDX-License-Identifier: GPL-3.0-or-later
"""Run an unchanged fixed service with its native Unix socket and own state."""
import hashlib
import os
import stat
from pathlib import Path

from .provider_state import ProviderState, STATE_ROOT
from .services import OwnedUnit, ServiceError, ServiceRetained, program_identity
from .storage import trusted_directory
from .tailscale_service import TailscaleScope


class RegisteredUnit(OwnedUnit):
    def stop_seconds(self):
        return 15


class RegisteredScope(TailscaleScope):
    def __init__(self, dns, definition, *, state_root=STATE_ROOT):
        self.definition = definition
        self.dns, self.files = dns, dns.files
        self.network = self.files.network
        kind = 'service_' + hashlib.sha256(definition.identifier.encode()).hexdigest()[:24]
        self.state = ProviderState(self.files, kind, state_root)
        self.runtime = 'karyo-service-' + self.network.spec.token
        self.directory = Path('/run') / self.runtime
        self.socket = self.directory / definition.socket
        self.data = self.state.path / 'data'
        self.socket_identity = None
        self.unit = RegisteredUnit(self.network.store, self.network.spec, 'registered-service', 0,
            self.network.command, network=self.network.identity, declared_program=definition.executable)

    def properties(self):
        values = super().properties()
        if self.definition.state_directory:
            values += ('BindPaths=' + str(self.data) + ':' + self.definition.state_directory,)
        return values

    def verify(self):
        super().verify()
        if self.definition.state_directory:
            actual = Path('/proc', str(self.unit.identity.pid), 'root') / self.definition.state_directory.lstrip('/')
            left, right = os.stat(actual), os.stat(self.data)
            if (left.st_dev, left.st_ino) != (right.st_dev, right.st_ino):
                raise ServiceRetained(self.unit)

    def arguments(self):
        return self.definition.render(state=self.data, runtime=self.directory, socket=self.socket, gid=self.files.plan.gid)

    def preflight(self):
        self.network.verify(); self.dns.services.verify()
        if self.network.contents != 'tunnel':
            raise ServiceError('The owner must delegate its namespace-local tunnel first')
        if set(self.network._inventory(inside=True)) - {'lo', 'eth0'}:
            raise ServiceError('Disconnect the existing workspace VPN before starting another')
        program_identity(self.definition.executable)

    def status(self):
        # Readiness is an owned listening socket. The daemon keeps its native
        # protocol; no custom handshake, provider API or modified client binary.
        self.capture_socket()

    def configure_operator(self):
        self.verify()
        parent = trusted_directory(self.directory)
        try:
            node = os.stat(self.socket.name, dir_fd=parent, follow_symlinks=False)
            if (node.st_dev, node.st_ino) != self.socket_identity or not stat.S_ISSOCK(node.st_mode):
                raise ServiceRetained(self.unit)
            os.chown(self.socket.name, 0, self.files.plan.gid, dir_fd=parent, follow_symlinks=False)
            os.chmod(self.socket.name, 0o660, dir_fd=parent, follow_symlinks=False)
        finally:
            os.close(parent)
        self.verify()
