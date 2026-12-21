# SPDX-License-Identifier: GPL-3.0-or-later
"""One unchanged, owner-controlled service behind a closed transport gate."""
from pathlib import Path

from .journal import JournalRetained
from .journal_service_state import state_receipt
from .provider_state import STATE_ROOT
from .registered_service import RegisteredScope
from .service_declaration import load_inner
from .stock_services import StockService, receipt, validate_stock
from .vpn_chain_topology import _links
from .vpn_chain_uplink import TransportNetwork


def validate_inner(record):
    value = record['inner_service']
    validate_stock({'registered': value})
    dns = record.get('inner_dns')
    if (dns is None or dns['pending'] is not None or dns['resolver'] is None
            or value['pending'] == 'operator-prepare'
            or 'session' in record and value['pending'] is not None):
        raise ValueError('Missing private service context or invalid launch phase')
    unit = value['unit']
    if unit is None:
        return
    if unit['namespace'] != record['vpn_chain']['proof']['domains']['inner']:
        raise ValueError('Service is outside its captured network')
    for key in ('dns', 'outer_dns', 'inner_dns'):
        for component in ('resolver', 'bus'):
            other = record[key][component]
            if unit['pid'] == other['pid'] or unit['runtime'][0] in other['runtime']:
                raise ValueError('Service shares a resolver resource')


class InnerScope(RegisteredScope):
    # Some native listeners create world-writable socket nodes. The
    # parent must already be inaccessible at bind time, including on restart.
    runtime_mode = 0o700

    def __init__(self, dns, definition, path):
        target = dns.files.network
        if (not isinstance(target, TransportNetwork) or target.role != 'inner'
                or target.owner is not dns.network.network or dns.key != 'inner_dns'):
            raise JournalRetained('An inner service needs its own captured resolver')
        super().__init__(dns, definition, state_root=STATE_ROOT / 'chain-inner')
        self.path = path
        self.runtime = 'karyo-inner-' + target.spec.token
        self.directory = Path('/run') / self.runtime
        self.socket = self.directory / definition.socket

    def start(self):
        raise JournalRetained('Only a journaled launch may start a gateway service')

    def configure_operator(self):
        raise JournalRetained('Application access to this service is disabled')

    def properties(self):
        values = super().properties()
        if self.definition.environment:
            options = ' '.join(self.definition.environment).format(state=self.data, runtime=self.directory)
            values = tuple(item + ' ' + options if item.startswith('Environment=') else item for item in values)
        if self.definition.empty_config:
            values += ('TemporaryFileSystem=/etc/' + self.definition.empty_config + ':ro,nosuid,nodev,noexec',)
        return values

    def check_policy(self):
        target = self.network
        target.check_admission()
        target.owner.controller.check_service_start(self.path)
        account = self.state.account
        current = target.store.settings(account.name)
        if (current.vpn_chain != self.path.policy or self.definition.workstation_only and not current.workstation
                or self.definition != load_inner(self.path.policy.inner, expected=self.definition.digest)):
            raise JournalRetained('Installed service no longer matches the workspace policy')

    def preflight(self):
        self.check_policy()
        self.dns.services.verify()
        record = self.dns.journal.record(self.dns.token)
        self.dns.network.applications(record)
        wanted = {'lo', 'outer', 'apps'}
        if self.path.policy.outer_loss == 'direct-inner-only':
            wanted.add('eth0')
        actual = _links(self.network.domain.pin)
        if set(actual) != wanted:
            raise JournalRetained('Unexpected interface in protected transport')
        consumers = self.network._ip('netns', 'pids', self.network.name).split()
        if consumers != [str(self.dns.services.resolver.identity.pid)]:
            raise JournalRetained('Unexpected consumer in protected transport')


class InnerService(StockService):
    """Reuse the native worker receipt and process recovery, never operator handoff."""

    def __init__(self, owner, definition=None, path=None):
        self.owner = owner
        self.kind = 'registered'
        if definition is None:
            value = self.record()
            definition = load_inner(value['declaration'], expected=value['digest'])
        self.definition = definition
        self.scope = InnerScope(owner, definition, path)

    def record(self):
        return self.owner.journal.record(self.owner.token)['inner_service']

    def update(self, **changes):
        journal = self.owner.journal
        before = journal.record(self.owner.token)
        journal.change(before, dict(before, inner_service=dict(before['inner_service'], **changes)))

    def remove_record(self):
        journal = self.owner.journal
        before = journal.record(self.owner.token)
        after = dict(before)
        del after['inner_service']
        journal.change(before, after)

    @classmethod
    def start(cls, owner, path, digest):
        before = owner.journal.record(owner.token)
        if ('inner_service' in before or 'session' in before or 'chain_dns' in before or 'inner_dns' not in before
                or not owner.files.network.store._locked):
            raise JournalRetained('Expected an unused transport before login')
        definition = load_inner(path.policy.inner, expected=digest)
        service = cls(owner, definition, path)
        service.scope.preflight()
        intent = dict(pending='state-prepare', declaration=definition.identifier,
                      digest=definition.digest, state=None, unit=None, socket=None)
        owner.journal.change(before, dict(before, inner_service=intent))
        try:
            service.scope.prepare_state()
            service.update(pending='service-start', state=state_receipt(service.scope.state))
            service.launch()
            return service
        except BaseException:
            service.scope.release_handles()
            raise

    def launch(self):
        self.scope.start_prepared()
        self.update(pending=None, unit=receipt(self.scope), socket=list(self.scope.socket_identity))
        self.verify()
        self.scope.check_policy()
        self.scope.network.owner.watch_inner(self.scope.path, self.scope.unit.pidfd)

    def resume(self):
        raise JournalRetained('Restored transport receipts permit retirement only')

    def close(self):
        if not self.scope.network.owner.retired:
            raise JournalRetained('Revoke the protected gateway before stopping the service')
        super().close()
