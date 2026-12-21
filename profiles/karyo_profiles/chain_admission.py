# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind a seat switch to the live child gateway under the configuration lock."""
from dataclasses import asdict
import os

from .journal_chain import JournalChainNetwork
from .journal_session import graphical_receipt
from .switching import ProviderUnavailable


def _running(process):
    return not process.closed and process.pidfd is not None and not process.process.exited(process.pidfd)


def destination_guard(registry, account, settings, destination):
    """Inspect expensive kernel ownership before the lock/seat deadline.

    Return a short final check after password locks and caller validation.
    Neither step launches a service or authorizes traffic.
    """
    chain = settings.vpn_chain
    journal = registry.journal
    records = [row for row in journal.snapshot()['profiles']
               if 'vpn_chain' in row and row['account']['uid'] == account.uid]
    if chain is None:
        if records:
            raise ProviderUnavailable()
        return None
    if len(records) != 1 or not registry.store._locked:
        raise ProviderUnavailable()
    record = records[0]
    direct = 'host_network_policy' in record
    required = ('session', 'vpn_chain', 'chain_dns', 'dns', 'host_network_policy' if direct else 'host_bus')
    if (record['account'] != asdict(account) or record['pending'] is not None
            or any(key not in record or record[key]['pending'] is not None for key in required)
            or 'refresh' in record['dns'] or not record['session']['graphical']):
        raise ProviderUnavailable()

    token = record['token']
    scope = registry.profiles.get(token)
    if (scope is None or scope.token != token or scope.journal is not journal
            or scope.manager.account != account or not isinstance(scope.network, JournalChainNetwork)
            or scope.network.journal is not journal or scope.chain_forwarder is None
            or (scope.host_bus is None) != direct or scope.graph is None):
        raise ProviderUnavailable()
    graph, forwarder = scope.graph, scope.chain_forwarder
    bus = scope.host_bus
    proxy = None if direct else bus.scope
    if direct:
        node = os.stat('/run/dbus/system_bus_socket')
        socket_identity = node.st_dev, node.st_ino
    else:
        socket_identity = proxy.socket_identity
    network = scope.dns.files.network
    if (graph.identity is None or graph.manager is not scope.manager or graph.host_bus is not scope.host_bus
            or graph.network is not network or graph.store is not registry.store
            or (proxy is not None and proxy.network is not network) or forwarder.dns is not scope.dns
            or graph.identity.login.id != destination.id or graph.vt != destination.vt
            or graph.account != account or not graph.entered):
        raise ProviderUnavailable()

    def current():
        if (scope.closed or registry.profiles.get(token) is not scope or scope.graph is not graph
                or scope.chain_forwarder is not forwarder or token not in journal.known
                or token in registry.deferred or token in registry.returned
                or not _running(graph) or not _running(scope.manager) or (proxy is not None and not _running(proxy.unit))):
            raise ProviderUnavailable()

    current()
    binding = forwarder.session_path(chain)
    if binding is None or scope.network.applications(record).identity != network.identity:
        raise ProviderUnavailable()
    scope.verify_consumers()
    if graphical_receipt(graph) != record['session']['graphical']:
        raise ProviderUnavailable()

    def recheck():
        current()
        if (not registry.store._locked or registry.store.settings(account.name) != settings
                or registry.profiles[token].host_bus is not bus or journal.record(token) != record
                or forwarder.session_path(chain) != binding):
            raise ProviderUnavailable()
        if direct:
            from .host_network_policy import verify_host_network_policy
            verify_host_network_policy(journal, scope.network.network, accounts=scope.dns.files.accounts,
                                       sessions=scope.manager.sessions)
        # The same PID may have exec'd another program or changed its mounts.
        root = '/proc/' + str(graph.pid)
        for suffix, wanted in (('/exe', graph.compositor), ('/ns/net', network.identity),
                               ('/root/run/dbus/system_bus_socket', socket_identity)):
            node = os.stat(root + suffix)
            if (node.st_dev, node.st_ino) != wanted:
                raise ProviderUnavailable()
        current()

    return recheck
