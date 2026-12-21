# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind a single declared outer worker to the captured client and transport."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import stat

from .journal import unique_object
from .model import root_file
from .services import program_identity
from .storage import trusted_directory
from .vpn_chain_topology import _links
from .vpn_chain_uplink import TransportNetwork, _port
from .worker_collection import WorkerCollection
from .worker_declaration import InstalledDeclaration, IDENTIFIER
from .worker_errors import WorkerPending
from .worker_record import opaque, origin, validate_worker


DIRECTORY = Path('/usr/share/karyo/outer-clients')


@dataclass(frozen=True)
class OuterPackage:
    digest: str
    worker: InstalledDeclaration
    argv: tuple
    program: tuple

    @classmethod
    def load(cls, identifier, expected):
        if not isinstance(identifier, str) or not IDENTIFIER.fullmatch(identifier):
            raise ValueError('An installed outer client identifier is required')
        opaque(expected, 64)
        fd = trusted_directory(DIRECTORY)
        try:
            name = identifier + '.json'
            text = root_file(name, dir_fd=fd)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if info.st_gid or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o644:
                raise ValueError('Unsafe outer package declaration')
        finally:
            os.close(fd)
        if hashlib.sha256(text.encode()).hexdigest() != expected:
            raise PermissionError('The installed outer package changed')
        spec = json.loads(text, object_pairs_hook=unique_object)
        if (not isinstance(spec, dict) or set(spec) != {'version', 'id', 'worker_sha256', 'argv'}
                or type(spec['version']) is not int or spec['version'] != 1 or spec['id'] != identifier):
            raise ValueError('Invalid outer package declaration')
        argv = spec['argv']
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 17
                or any(not isinstance(arg, str) or not 1 <= len(arg.encode()) <= 4096
                       or any(ch in arg for ch in '\0\n\r$%') for arg in argv)
                or not argv[0].startswith('/usr/') or os.path.realpath(argv[0]) != argv[0]):
            raise ValueError('A fixed installed client and literal arguments are required')
        worker = InstalledDeclaration.capture(identifier)
        if worker.digest != spec['worker_sha256'] or len(worker.declaration.resources.interfaces) != 1:
            raise PermissionError('The declared outer tunnel worker changed')
        return cls(expected, worker, tuple(argv), program_identity(argv[0]))

    def verify(self):
        if self != type(self).load(self.worker.declaration.identifier, self.digest):
            raise PermissionError('The captured client package changed')


def validate_outer(record, account):
    client = record.get('outer_client')
    if (not isinstance(client, dict) or set(client) != {'id', 'digest', 'worker', 'pending', 'caller', 'invocation'}
            or client['pending'] not in (None, 'start', 'stop')
            or not isinstance(client['id'], str) or not IDENTIFIER.fullmatch(client['id'])
            or 'session' not in record or 'vpn_chain' not in record
            or 'activation_bus' not in record or record['activation_bus']['pending'] is not None):
        raise ValueError('Missing outer client or its captured session')
    opaque(client['digest'], 64)
    opaque(client['worker'], 64)
    if client['pending'] == 'start':
        if client['invocation'] is not None or client['caller'] is not None or 'outer_workers' in record:
            raise ValueError('Ambiguous outer client launch')
        return
    token = record['token']
    opaque(client['invocation'])
    namespace = record['vpn_chain']['proof']['domains']['outer']
    origin(client['caller'], account.uid, namespace, outer_token=token)
    if client['caller']['gid'] != account.gid:
        raise ValueError('Outer client group differs from the profile')
    if 'outer_workers' not in record:
        return
    workers = record['outer_workers']
    if client['pending'] or not isinstance(workers, dict) or len(workers) != 1:
        raise ValueError('Expected one worker for the live outer client')
    instance, receipt = next(iter(workers.items()))
    opaque(instance)
    declaration = validate_worker(receipt, account.uid, account.gid, namespace, outer_token=token)
    if (receipt['origin'] != client['caller'] or declaration.identifier != client['id']
            or receipt['declaration']['sha256'] != client['worker']
            or len(declaration.resources.interfaces) != 1
            or receipt['recovery'] is not None and receipt['recovery']['id'] == instance):
        raise ValueError('The worker does not belong to this client')


class OuterWorkers(WorkerCollection):
    key = 'outer_workers'

    def __init__(self, scope):
        super().__init__(scope)
        self.watch = None

    def close_watch(self):
        transport = getattr(self.scope, 'transport', None)
        if transport is not None:
            transport.close()
        if self.watch is not None:
            self.watch.close()
            self.watch = None

    def retire(self, instance):
        # Withdraw before notifying the caller or permitting any replacement.
        self.close_watch()
        super().retire(instance)

    def release_handles(self):
        self.close_watch()
        super().release_handles()

    def occupied(self):
        network = self.scope.network.network
        if not isinstance(network, TransportNetwork) or network.role != 'outer':
            raise PermissionError('Worker requires the outer service network')
        network.check_admission()
        proof = self.journal.record(self.scope.token)['vpn_chain']['proof']
        ports = _links(network.domain.pin)
        if set(ports) != {'lo', 'eth0', 'service'}:
            return True
        for key, name, side, opposite, peer in (
                ('physical', 'eth0', 1, network.owner.roles.upstream, 'outer'),
                ('carrier', 'service', 0, network.owner.roles.inner, 'outer')):
            ends = proof['links'][key]
            if (list(_port(ports[name])) != ends[side]
                    or list(_port(_links(opposite)[peer])) != ends[1-side]):
                raise PermissionError('The captured outer link pair changed')
        return False

    def start(self, context, installed, owner, request, **options):
        if (context.scope is not self.scope or installed != self.scope.package.worker
                or not self.scope.accepting):
            raise WorkerPending('The outer client cannot acquire this worker')
        from .vpn_chain_kernel import OuterWatch
        instance, descriptor = super().start(context, installed, owner, request, **options)
        try:
            transport = self.scope.transport
            if transport is not None:
                transport.bind(request)
            if self.watch is None:
                network = self.scope.network.network.owner
                self.watch = OuterWatch(network.controller, self.scope.unit.pidfd, self.live[instance].unit.pidfd)
            return instance, descriptor
        except BaseException:
            os.close(descriptor)
            self.retire(instance)
            raise
