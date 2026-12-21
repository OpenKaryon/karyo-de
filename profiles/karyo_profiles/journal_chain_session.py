# SPDX-License-Identifier: GPL-3.0-or-later
"""Quarantine a chained child before reconciling its captured login."""
from dataclasses import asdict
import os

from .credentials import LocalAccounts
from .journal import JournalRetained, validate_account
from .journal_chain import JournalChainNetwork, _restore_closed
from .journal_dns import JournalDNS, process_gone
from .journal_host_bus import JournalHostBus
from .journal_network import offline
from .journal_session_cleanup import closed_graph, removing_manager
from .logind import Sessions
from .networks import NetworkSpec
from .user_manager import ManagerPending, UserManagerScope
from .vpn_chain_uplink import ChainUplink


def retire_child(journal, store, record, *, accounts=None, sessions=None):
    """Run under the profile lock. Never reissue permits from a saved session."""
    if not store._locked or journal.record(record['token']) != record:
        raise JournalRetained('Cannot reconcile a changed child lease')
    account = validate_account(record['account'])
    network = ChainUplink(store, NetworkSpec(account.uid, record['token']))
    lease = JournalChainNetwork(journal, network)
    accounts = LocalAccounts() if accounts is None else accounts
    sessions = Sessions() if sessions is None else sessions
    dns = proxy = manager = None
    try:
        # Even a live manager or an interrupted login must lose both upstream
        # paths before we inspect its processes or decide to defer cleanup.
        _restore_closed(network, record)
        if asdict(accounts.by_uid(account.uid)) != record['account']:
            raise JournalRetained('The chained login account changed')
        if 'outer_client' in record:
            from .chain_client import retire_outer
            retire_outer(journal, lease, account, accounts)
            record = journal.record(lease.token)
        value = record['session']
        if value['manager'] is None:
            raise JournalRetained('Missing acknowledgement of the prepared manager')
        graph = value['graphical']
        if graph and not process_gone(graph['pid'], graph['start']):
            raise ManagerPending('The isolated graphical login is still active')
        dns = JournalDNS.restore_observers(journal, lease, accounts=accounts)
        filtered = value.get('bus_view') == 'host-proxy'
        if not filtered:
            from .host_network_policy import verify_host_network_policy
            verify_host_network_policy(journal, network, accounts=accounts, sessions=sessions)
        observer = UserManagerScope(dns.files, host_bus=filtered, draining=True)
        if sessions.owners(account.uid) or not observer.inactive(observer.info()):
            raise ManagerPending('Waiting for the quarantined user manager to exit')
        if 'host_bus' in record:
            proxy = JournalHostBus.restore(journal, dns)
        allowed = () if proxy is None or proxy.scope.unit.closed else (proxy.scope.unit,)
        offline(account, accounts, sessions, workers=allowed)
        closed_graph(observer, value, sessions)
        manager = removing_manager(dns.files, value['manager'], host_bus=filtered, draining=True,
                                   allow_missing=value['pending'] == 'manager-close')
        offline(account, accounts, sessions, workers=allowed)
        closing = dict(record, session=dict(value, pending='manager-close', graphical=None))
        if record != closing:
            journal.change(record, closing)
        if proxy is not None:
            proxy.close(sessions=sessions)
        manager.close()
        if os.path.lexists(manager.directory):
            raise JournalRetained('The manager policy reappeared during cleanup')
        before = journal.record(lease.token)
        after = dict(before)
        del after['session']
        journal.change(before, after)
        # Ordinary chain recovery can now drain the DNS and upstream layers.
    finally:
        if manager is not None and manager.fd is not None:
            os.close(manager.fd)
        if proxy is not None:
            proxy.release_handles()
        if dns is not None:
            dns.release_handles()
        lease.release_domains()
        if network.fd is not None:
            os.close(network.fd)
