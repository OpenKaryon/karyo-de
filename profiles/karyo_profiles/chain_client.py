# SPDX-License-Identifier: GPL-3.0-or-later
"""One supervised graphical carrier, with its own worker collection."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import stat
from types import SimpleNamespace

from .chain_caller import OuterClientUnit
from .chain_worker import OuterPackage, OuterWorkers
from .journal import JournalRetained
from .worker_origin import node


def compositor_socket(graph):
    graph.verify()
    uid = graph.account.uid
    base = Path('/proc', str(graph.pid))
    sockets = set()
    for fd in (base / 'fd').iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue
        if target.startswith('socket:['):
            sockets.add(target[8:-1])
    matches = set()
    for line in (base / 'net/unix').read_text().splitlines()[1:]:
        fields = line.split(maxsplit=7)
        if (len(fields) != 8 or fields[6] not in sockets or fields[4] != '0001'
                or not int(fields[3], 16) & 0x10000
                or not re.fullmatch('/run/user/' + str(uid) + '/wayland-[0-9]{1,6}', fields[7])):
            continue
        path = Path(fields[7])
        info = path.lstat()
        if stat.S_ISSOCK(info.st_mode) and info.st_uid == uid:
            matches.add((path.name, info.st_dev, info.st_ino))
    if len(matches) != 1:
        raise PermissionError('Missing unique compositor listener')
    graph.verify()
    return matches.pop()


@dataclass(frozen=True)
class OuterContext:
    scope: object
    origin: object
    desktop_token: str
    manager_identity: object

    def verify(self, *, require_active=True):
        scope = self.scope
        if self.desktop_token != scope.token or scope.manager.identity != self.manager_identity:
            raise PermissionError('The desktop was replaced')
        scope.current(require_active)
        if self.origin.bus is not scope.producer.lookup or self.origin.verify() != scope.unit.caller:
            raise PermissionError('Lost the bound outer client')
        return scope.unit.caller


class OuterClient:
    def __init__(self, registry, child, digest):
        self.registry, self.child = registry, child
        self.manager, self.token, self.journal = child.manager, child.token, child.journal
        self.policy = registry.store.settings(self.manager.account.name).vpn_chain
        self.package = OuterPackage.load(self.policy.outer, digest)
        self.activation = child.dns.activation
        self.dns = self.activation.outer
        self.network = SimpleNamespace(network=self.dns.files.network)
        self.unit = OuterClientUnit(self.activation, self.package.argv[0])
        self.workers = OuterWorkers(self)
        self.transport = None
        self.accepting = False
        self.producer = self.proof = None

    def session(self, active):
        registry, child = self.registry, self.child
        if (not registry.store._locked or registry.profiles.get(self.token) is not child
                or child.closed or self.journal is not registry.journal
                or child.manager is not self.manager or child.dns.activation is not self.activation
                or child.dns.transports.get('outer') is not self.dns
                or self.network.network.owner is not child.network.network
                or child.chain_forwarder.session_path(self.policy) is None
                or registry.store.settings(self.manager.account.name).vpn_chain != self.policy
                or not child.graph.entered or child.graph.process.exited(child.graph.pidfd)
                or self.manager.process.exited(self.manager.pidfd)):
            raise PermissionError('Outer activation requires the original desktop')
        if active:
            session = self.manager.sessions.get(child.graph.identity.login.id)
            if (session is None or session.uid != self.manager.account.uid
                    or session.name != self.manager.account.name or session.locked or not session.active):
                raise PermissionError('The desktop must be active and unlocked')

    def current(self, active=True):
        self.session(active)
        if (not self.accepting or self.producer is None or self.producer.lost
                or self.child.outer_client is not self or self.unit.closed
                or self.unit.process.exited(self.unit.pidfd)
                or self.journal.record(self.token)['outer_client'] != self.proof):
            raise PermissionError('The outer client is no longer available')

    def context(self, origin, identifier):
        self.current()
        if identifier != self.policy.outer or origin.bus is not self.producer.lookup:
            raise PermissionError('Unknown outer worker')
        self.package.verify()
        self.unit.check_sender(origin)
        result = OuterContext(self, origin, self.token, self.manager.identity)
        result.verify()
        return result

    def launch(self, producer):
        self.session(True)
        before = self.journal.record(self.token)
        if ('outer_client' in before or self.child.outer_client is not None
                or producer.outer is not self or before['session']['pending'] is not None):
            raise JournalRetained('An outer client cannot start in this lifecycle phase')
        self.producer = producer
        display = compositor_socket(self.child.graph)
        self.package.verify()
        intent = dict(id=self.policy.outer, digest=self.package.digest, worker=self.package.worker.digest,
                      pending='start', invocation=None, caller=None)
        pending = dict(before, outer_client=intent)
        self.journal.change(before, pending)
        self.child.outer_client = self
        self.unit.launch(self.package.argv[1:], display=display[0])
        self.proof = dict(intent, pending=None, invocation=self.unit.identity.invocation,
                          caller=json.loads(json.dumps(asdict(self.unit.caller))))
        self.journal.change(pending, dict(before, outer_client=self.proof))
        self.session(True)
        if display != compositor_socket(self.child.graph):
            raise PermissionError('The active compositor changed during launch')
        self.accepting = True

    def close(self):
        self.accepting = False
        if self.transport is not None:
            self.transport.close()
        self.workers.close()
        if self.proof is None:
            raise JournalRetained('Outer client launch has no acknowledgement')
        close_client(self.journal, self.token, self.unit, self.proof)
        self.child.outer_client = None
        self.producer.close()

    def release_handles(self):
        if self.transport is not None:
            self.transport.close()
        self.workers.release_handles()
        if self.unit.pidfd is not None:
            self.unit.process.close(self.unit.pidfd)
            self.unit.pidfd = None
        if self.producer is not None:
            self.producer.close()


def close_client(journal, token, unit, proof):
    before = journal.record(token)
    if ('outer_workers' in before or before['outer_client'] not in (proof, dict(proof, pending='stop'))):
        raise JournalRetained('The outer client is occupied or changed')
    if not unit.closed and not unit.process.exited(unit.pidfd):
        unit.verify()
        if (node('/sys/fs/cgroup' + unit.identity.cgroup) != tuple(proof['caller']['cgroup_node'])
                or node('/proc/' + str(unit.identity.pid) + '/ns/mnt') != tuple(proof['caller']['mount'])):
            raise JournalRetained('The outer client mount or cgroup changed')
    closing = dict(before, outer_client=dict(proof, pending='stop'))
    if closing != before:
        journal.change(before, closing)
    unit.close()
    if unit.cgroup_pids():
        raise JournalRetained('The outer client retained a consumer')
    after = dict(closing)
    del after['outer_client']
    journal.change(closing, after)


def retire_outer(journal, lease, account, accounts):
    """Retire the captured caller after owner loss. Never recreate its bus authority."""
    from .journal_dns import JournalDNS
    proof = journal.record(lease.token)['outer_client']
    if proof['pending'] == 'start':
        raise JournalRetained('An unacknowledged client requires review')
    dns = JournalDNS.restore_observers(journal, lease, accounts=accounts, transport='outer')
    workers = unit = None
    try:
        network = dns.files.network
        unit = OuterClientUnit.for_removal(network, proof)
        # A surviving client can keep the tunnel open even after worker EOF.
        # Release only the verified caller cgroup, preserving the receipt until
        # the worker and its claimed resources have also disappeared.
        unit.close()
        scope = SimpleNamespace(network=SimpleNamespace(network=network), dns=dns,
                                manager=SimpleNamespace(account=account, identity=None),
                                journal=journal, token=lease.token)
        workers = OuterWorkers(scope)
        workers.restore()
        workers.close()
        close_client(journal, lease.token, unit, proof)
    finally:
        if unit is not None and unit.pidfd is not None:
            unit.process.close(unit.pidfd)
        if workers is not None:
            workers.release_handles()
        dns.release_handles()
