# SPDX-License-Identifier: GPL-3.0-or-later
"""Track the private forwarder independently from its mutable DNS inventory."""
import os

from .journal import JournalRetained
from .journal_dns import restore_unit, unit_receipt
from .journal_dns_record import validate_unit
from .vpn_chain_forwarder import ForwarderUnit, _listeners


def validate_forwarder(value, namespace):
    if (not isinstance(value, dict) or set(value) != {'pending', 'unit'}
            or value['pending'] not in ('start', 'listen', 'stop', None)):
        raise ValueError('Invalid application DNS forwarder')
    if value['pending'] == 'start':
        if value['unit'] is not None:
            raise ValueError('Unexpected forwarder creation receipt')
        return
    validate_unit(value['unit'], 'dns-forwarder')
    if value['unit']['namespace'] != namespace:
        raise ValueError('Forwarder is outside the application network')


class JournalForwarder:
    def __init__(self, journal, dns):
        self.journal, self.dns, self.token = journal, dns, dns.token
        self.unit = ForwarderUnit(dns.files)
        self.proof = None
        # Bind the original process handles once, before publishing. A
        # replacement in a mutable observer must not renew this generation.
        self.dependencies = tuple(unit for observer in dns.transports.values()
                                  for unit in (observer.services.bus, observer.services.resolver))
        if dns.inner_service is not None:
            self.dependencies += (dns.inner_service.scope.unit,)
        if getattr(dns, 'activation', None) is not None:
            self.dependencies += (dns.activation.unit,)

    def _proof(self):
        return unit_receipt(self.dns.files, 'dns-forwarder', self.unit)

    @classmethod
    def start(cls, journal, dns, view):
        dns.services.verify()
        scope = cls(journal, dns)
        dns.files.network.check_admission()
        before = journal.record(scope.token)
        if 'chain_dns' in before:
            raise JournalRetained('An application forwarder is already registered')
        pending = dict(before, chain_dns={'pending': 'start', 'unit': None})
        journal.change(before, pending)
        try:
            scope.unit.launch(view)
            proof = scope.proof = scope._proof()
            listening = dict(before, chain_dns={'pending': 'listen', 'unit': proof})
            journal.change(pending, listening)
            scope.unit.ready()
            journal.change(listening, dict(before, chain_dns={'pending': None, 'unit': proof}))
            return scope
        except BaseException:
            scope.release_handles()
            raise

    @classmethod
    def restore(cls, journal, dns):
        value = journal.record(dns.token)['chain_dns']
        validate_forwarder(value, list(dns.files.network.identity))
        if value['pending'] == 'start':
            raise JournalRetained('Unacknowledged forwarder creation requires review')
        scope = cls(journal, dns)
        # Reattach only for cleanup. A dead unit cannot attest a working view.
        scope.proof = value['unit']
        restore_unit(dns.files, 'dns-forwarder', scope.unit, scope.proof, removing=True)
        return scope

    def verify(self):
        self.dns.services.verify()
        self.dns.files.network.check_admission()
        value = self.journal.record(self.token)['chain_dns']
        if value['pending'] is not None or self.unit.closed or value['unit'] != self._proof():
            raise JournalRetained('Lost the application DNS forwarder')
        self.unit.ready()

    def _live(self):
        # The fast path runs outside the controller lock. Keep it bounded
        # and recheck the pinned processes after reading the socket table.
        units = (self.unit, self.dns.services.bus, self.dns.services.resolver, *self.dependencies)

        def running():
            return all(not unit.closed and unit.pidfd is not None
                       and not unit.process.exited(unit.pidfd) for unit in units)

        try:
            return running() and _listeners(self.unit.identity.pid) and running()
        except (OSError, ValueError):
            return False

    def session_path(self, policy):
        owner = self.dns.files.network.owner
        if owner.retired or owner.uncertain or owner.controller is None:
            return None
        return owner.controller.session_path(policy, self._live)

    def publish(self, path):
        self.verify()
        self.dns.files.network.owner.controller.application_dns(path, self._live)

    def close(self):
        before = self.journal.record(self.token)
        value = before['chain_dns']
        if (self.proof is None or value['unit'] != self.proof
                or not self.unit.closed and self._proof() != self.proof):
            raise JournalRetained('The forwarder changed before retirement')
        owner = self.dns.files.network.owner
        if not owner.retired:
            owner.controller.application_dns()
        closing = dict(before, chain_dns=dict(value, pending='stop'))
        if before != closing:
            self.journal.change(before, closing)
        self.unit.close()
        if self.unit.cgroup_pids() or os.path.lexists('/run/credentials/' + self.unit.name):
            raise JournalRetained('The forwarder retained consumers or credentials')
        after = dict(closing)
        del after['chain_dns']
        self.journal.change(closing, after)

    def release_handles(self):
        if self.unit.pidfd is not None:
            self.unit.process.close(self.unit.pidfd)
            self.unit.pidfd = None
