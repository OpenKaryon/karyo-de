# SPDX-License-Identifier: GPL-3.0-or-later
"""Journal a workspace network chain. Recovery has no permit-issuing path."""
import os
import re

from .journal import JournalRetained, validate_account
from .journal_network import JournalNetwork, namespace_processes, offline, receipt
from .networks import NetworkSpec, pin_namespace
from .vpn_chain_kernel import NetworkPin
from .vpn_chain_topology import ChainNetworks, _ip, _links
from .vpn_chain_uplink import ApplicationNetwork, ChainDomain, ChainUplink, _port


# The order also defines which missing domains a removal may explain.
REMOVAL = ('apps', 'inner', 'outer')
PAIRS = {
    'physical': ('upstream', 'outer', 'outer', 'eth0'),
    'carrier': ('outer', 'service', 'inner', 'outer'),
    'applications': ('inner', 'apps', 'apps', 'eth0'),
    'direct': ('upstream', 'service', 'inner', 'eth0'),
}


def validate_chain(value, network):
    if (not isinstance(value, dict) or set(value) != {'pending', 'proof'}
            or value['pending'] not in (None, 'create', 'remove')):
        raise ValueError('Invalid gateway mutation')
    proof = value['proof']
    if value['pending'] == 'create':
        if proof is not None:
            raise ValueError('Unexpected gateway creation proof')
        return
    if not isinstance(proof, dict) or set(proof) != {'domains', 'links'}:
        raise ValueError('Missing gateway proof')
    domains, links = proof['domains'], proof['links']
    if not isinstance(domains, dict) or set(domains) != set(REMOVAL):
        raise ValueError('Incomplete network domains')
    identities = {tuple(network['namespace'])}
    for pair in domains.values():
        if (not isinstance(pair, list) or len(pair) != 2
                or any(type(n) is not int or not 0 < n < 2**64 for n in pair)
                or tuple(pair) in identities):
            raise ValueError('Invalid or overlapping domain identity')
        identities.add(tuple(pair))
    if not isinstance(links, dict) or set(links) not in (set(PAIRS), set(PAIRS) - {'direct'}):
        raise ValueError('Invalid gateway links')
    indices = {('upstream', network['indices'][1])}
    for name, ends in links.items():
        if not isinstance(ends, list) or len(ends) != 2:
            raise ValueError('Expected a captured pair')
        for role, end in zip(PAIRS[name][::2], ends):
            if (not isinstance(end, list) or len(end) != 3
                    or any(type(n) is not int or not 1 < n < 2**31 for n in end[:2])
                    or not isinstance(end[2], str) or not re.fullmatch('[a-f0-9]{2}(:[a-f0-9]{2}){5}', end[2])
                    or (role, end[0]) in indices):
                raise ValueError('Invalid gateway port')
            indices.add((role, end[0]))
        if ends[0][:2] != ends[1][1::-1]:
            raise ValueError('Unpaired gateway ports')


def _pins(network):
    return {'upstream': NetworkPin(network.fd, network.identity),
            **{role: domain.pin for role, domain in network.domains.items()}}


def _proof(network):
    network.verify()
    rows = {role: _links(pin) for role, pin in _pins(network).items()}
    links = {}
    for name, (left, first, right, second) in PAIRS.items():
        if name == 'direct' and 'service' not in network.ports:
            continue
        links[name] = [list(_port(rows[left][first])), list(_port(rows[right][second]))]
    return {'domains': {role: list(domain.pin.identity) for role, domain in network.domains.items()},
            'links': links}


class JournalChainNetwork(JournalNetwork):
    """Use the ordinary login and account preflight for a forwarding-only owner."""

    @staticmethod
    def _check_policy(settings):
        if settings.vpn_chain is None:
            raise PermissionError("Missing protected gateway policy")

    @staticmethod
    def _allocate(store, spec, command):
        return ChainUplink(store, spec, command)

    def attach(self, policy, nets, endpoints, *, uid=None, mark=None):
        before = self.journal.record(self.token)
        store = self.network.store
        if not store._locked:
            raise PermissionError("Gateway attachment requires the configuration lock")
        configured = store.settings(before['account']['name'])
        self._check_policy(configured)
        if configured.vpn_chain != policy:
            raise PermissionError("The gateway policy changed before attachment")
        if 'vpn_chain' in before or before['network'] != receipt(self.network):
            raise JournalRetained('Expected an unused captured upstream')
        creating = dict(before, vpn_chain={'pending': 'create', 'proof': None})
        self.journal.change(before, creating)
        try:
            owner, path = self.network.attach(policy, nets, endpoints, uid=uid, mark=mark)
        except BaseException:
            # A refusal before the first native mutation leaves nothing to
            # review. Any attempted creation keeps its unproven intent.
            if not self.network.started and not self.network.uncertain and not self.network.domains:
                self.journal.change(creating, before)
            raise
        try:
            # Record ownership before the first fallible gate update. The path
            # is still blocked, and recovery can now prove what to remove.
            active = dict(before, vpn_chain={'pending': None, 'proof': _proof(self.network)})
            self.journal.change(creating, active)
            # Real workspaces must publish a fresh DNS view before any exit.
            owner.application_dns()
        except BaseException:
            self.network.retire()
            raise
        return owner, path

    def applications(self, record, *, recovery=False):
        layer = record['vpn_chain']
        if (record['token'] != self.token or layer['pending'] is not None
                or record['network'] != receipt(self.network) or layer['proof'] != _proof(self.network)):
            raise JournalRetained('The application network no longer matches its gateway')
        if recovery:
            return ApplicationNetwork.draining(self.network)
        return ApplicationNetwork(self.network)

    def release_domains(self):
        # Revoke the service binding before dropping the network descriptors.
        # Named namespaces remain journaled for recovery.
        self.network.close_watch()
        domains = self.network.domains
        for role in tuple(domains):
            os.close(domains.pop(role).pin.fd)

    def detach(self):
        before = self.journal.record(self.token)
        self.network.retire()
        chain = before['vpn_chain']
        if ('dns' in before or chain['pending'] not in (None, 'remove') or before['network'] != receipt(self.network)
                or _proof(self.network) != chain['proof']):
            raise JournalRetained('Workspace network ownership changed')
        _remove(self.journal, self.network, before)


def _remove(journal, network, before):
    closing = dict(before, vpn_chain=dict(before['vpn_chain'], pending='remove'))
    if closing != before:
        journal.change(before, closing)
    network.detach()
    remaining = dict(closing)
    del remaining['vpn_chain']
    journal.change(closing, remaining)


def _recover_domains(network, value):
    proof = value['proof']
    removing = value['pending'] == 'remove'
    for role in REMOVAL:
        name = network.name + '-' + role
        expected = tuple(proof['domains'][role])
        try:
            fd, identity = pin_namespace(name)
        except FileNotFoundError:
            if not removing or network.domains or namespace_processes(expected):
                raise JournalRetained('An unaccounted network domain disappeared') from None
            continue
        if identity != expected:
            os.close(fd)
            raise JournalRetained('A network domain name has been reused')
        network.domains[role] = ChainDomain(name, NetworkPin(fd, identity))
    pins = _pins(network)
    rows = {role: _links(pin) for role, pin in pins.items()}
    for name, ends in proof['links'].items():
        left, first, right, second = PAIRS[name]
        for role, device, end in ((left, first, ends[0]), (right, second, ends[1])):
            if role not in rows:
                continue
            if left not in rows or right not in rows:
                if device in rows[role]:
                    raise JournalRetained('Removed network still has a referenced link')
                continue
            if device not in rows[role] or _port(rows[role][device]) != tuple(end):
                raise JournalRetained('Captured gateway port changed')
            if role == 'upstream':
                network.ports[device] = tuple(end)
    return pins


def _restore_closed(network, record):
    network._guard()
    network.fd, network.identity = network._pin()
    if network.identity != tuple(record['network']['namespace']):
        raise JournalRetained('The gateway uplink was replaced')
    network.attempted = network.namespace_created = network.pair_attempted = True
    network.tagged = {'host', 'peer'}
    network.indices = tuple(record['network']['indices'])
    pins = _recover_domains(network, record['vpn_chain'])
    if receipt(network) != record['network']:
        raise JournalRetained('The gateway no longer owns its profile uplink')
    # Never construct a controller or restore readiness after a restart.
    # Close the application path and both upstream ports before checking
    # consumers. Leave the host-facing link alone for forwarding recovery.
    if 'apps' in pins:
        _ip(pins['apps'], 'link', 'set', 'dev', 'eth0', 'down')
    for device in network.ports:
        _ip(pins['upstream'], 'link', 'set', 'dev', device, 'down')
    network.started = network.retired = True
    if 'dns' in record:
        network.roles = ChainNetworks(pins['upstream'], pins['outer'], pins['inner'], pins['apps'])
        pair = record['vpn_chain']['proof']['links']['applications']
        network.application_pair = tuple(pair[1]), tuple(pair[0])


def _drain_services(journal, network, account, accounts, sessions):
    from .journal_dns import JournalDNS
    from .journal_host_bus import JournalHostBus

    lease = JournalChainNetwork(journal, network)
    dns = JournalDNS.restore_observers(journal, lease, accounts=accounts)
    proxy = None
    try:
        if 'host_bus' in journal.record(lease.token):
            proxy = JournalHostBus.restore(journal, dns)
            proxy.close(sessions=sessions)
        offline(account, accounts, sessions)
        if 'host_network_policy' in journal.record(lease.token):
            from .host_network_policy import retire_host_network_policy
            retire_host_network_policy(journal, network, accounts=accounts, sessions=sessions)
        if 'chain_dns' in journal.record(lease.token):
            from .journal_forwarder import JournalForwarder
            forwarder = JournalForwarder.restore(journal, dns)
            try:
                forwarder.close()
            finally:
                forwarder.release_handles()
        dns.close()
    finally:
        if proxy is not None:
            proxy.release_handles()
        dns.release_handles()


def recover_chains(journal, store, *, accounts, sessions, command=None, exclude=()):
    for record in journal.snapshot()['profiles']:
        if record['token'] in exclude or 'vpn_chain' not in record:
            continue
        if record['vpn_chain']['pending'] == 'create':
            raise JournalRetained('Incomplete chain creation requires ownership review')
        with store.locked():
            journal.guard()
            account = validate_account(record['account'])
            network = ChainUplink(store, NetworkSpec(account.uid, record['token']), command)
            try:
                _restore_closed(network, record)
                if 'dns' in record:
                    _drain_services(journal, network, account, accounts, sessions)
                    record = journal.record(record['token'])
                offline(account, accounts, sessions)
                _remove(journal, network, record)
            finally:
                for domain in network.domains.values():
                    os.close(domain.pin.fd)
                if network.fd is not None:
                    os.close(network.fd)
