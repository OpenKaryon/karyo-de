# SPDX-License-Identifier: GPL-3.0-or-later
"""Retain unsupported extension ownership; never invent a replacement daemon.

Stock VPNs use the profile's private service view or a registered desktop worker.
Old extension receipts require their original administrator-managed adapter.
"""
from .journal import JournalRetained
from .journal_dns import JournalDNS
from .runtime_services import restore_network_service, worker_pids


def validate_provider(value):
    raise ValueError("An optional provider receipt requires its original extension")


def restore_optional(journal, dns):
    if 'provider' in journal.record(dns.token):
        raise JournalRetained("Retain optional provider resources for administrator migration")
    return None


def refresh_optional(journal, dns, observer):
    if observer is not None:
        raise JournalRetained("An optional provider still owns this desktop context")
    return restore_optional(journal, dns)


def recover_providers(journal, store, *, exclude=(), **options):
    if any('provider' in record and record['token'] not in exclude
           for record in journal.snapshot()['profiles']):
        raise JournalRetained("Retain optional provider resources for administrator migration")


def restore_offline_services(journal, network, *, accounts=None):
    """Observe a captured provider alongside DNS; never stop a graphical owner."""
    record = journal.record(network.token)
    if not {'provider', 'network_service', 'host_bus'} & record.keys():
        return JournalDNS.restore(journal, network, accounts=accounts), None, None
    dns = JournalDNS.restore_observers(journal, network, accounts=accounts)
    provider = network_service = host_bus = None
    try:
        provider = restore_optional(journal, dns)
        network_service = restore_network_service(journal, dns)
        if 'host_bus' in record:
            from .journal_host_bus import JournalHostBus
            host_bus=JournalHostBus.restore(journal,dns)
        allowed = {str(pid) for pid in worker_pids(provider, network_service, host_bus)} | {str(dns.services.resolver.identity.pid)}
        values = network.network._ip("netns", "pids", network.network.name).splitlines()
        if set(values) - allowed:
            raise JournalRetained("Unknown consumers prevent offline profile reconciliation")
        dns.services.verify()
        if provider is not None and not provider.scope.unit.closed:provider.verify()
        return dns, provider, network_service
    except BaseException:
        if provider is not None: provider.release_handles()
        if network_service is not None:network_service.release_handles()
        dns.release_handles()
        raise
    finally:
        if host_bus is not None:host_bus.release_handles()
