# SPDX-License-Identifier: GPL-3.0-or-later
"""Start a protected child with all network permissions initially closed."""
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import os
import re

from .credentials import LocalAccount
from .dns import DNSSeed
from .forwarding import PRIVATE_POOL
from .journal_chain import JournalChainNetwork
from .journal_dns import JournalDNS
from .journal_forwarder import JournalForwarder
from .journal_forwarding import JournalForwarding
from .journal_session import JournalSession
from .model import DesktopAddress
from .networks import NetworkCommand
from .runtime_policy import forwarding_ready
from .switching import ProviderUnavailable
from .underlay import PhysicalUnderlay, discover_underlay
from .vpn_chain import ChainPolicy
from .vpn_chain_dns import ChainDNS
from .vpn_chain_recovery import validate_transport
from .vpn_chain_topology import ChainSubnets


@dataclass(frozen=True)
class ChainLaunch:
    """Immutable inventory supplied by the supervisor, never by the switch request."""
    account: LocalAccount
    policy: ChainPolicy
    nets: ChainSubnets
    dns: ChainDNS
    endpoints: tuple[tuple[str, IPv4Address, int], ...]
    mark: int | None = None
    physical: PhysicalUnderlay | None = None
    inner_digest: str | None = None
    outer_digest: str | None = None
    inventory_digest: str | None = None

    @property
    def transport_uid(self):
        return self.account.uid if self.mark is None else None

    def __post_init__(self):
        if (type(self.account) is not LocalAccount or type(self.policy) is not ChainPolicy
                or type(self.nets) is not ChainSubnets or type(self.dns) is not ChainDNS):
            raise ValueError('Missing protected workspace inventory')
        if self.inner_digest is not None and (
                not isinstance(self.inner_digest, str) or not re.fullmatch('[a-f0-9]{64}', self.inner_digest)):
            raise ValueError('Expected the installed inner service digest')
        if self.outer_digest is not None and (
                not isinstance(self.outer_digest, str) or not re.fullmatch('[a-f0-9]{64}', self.outer_digest)):
            raise ValueError('Expected the installed outer package digest')
        if self.inventory_digest is not None and (
                not isinstance(self.inventory_digest, str) or not re.fullmatch('[a-f0-9]{64}', self.inventory_digest)
                or self.mark is not None or not self.inner_digest or not self.outer_digest or self.physical is None):
            raise ValueError('Incomplete installed launch inventory')
        nets = self.nets
        if (nets.direct is not None) != (self.policy.outer_loss == 'direct-inner-only'):
            raise ValueError('Service link does not match the loss policy')
        validate_transport(nets.physical[2], self.endpoints, self.transport_uid, self.mark)
        upstream = DesktopAddress.for_uid(self.account.uid).subnet
        if self.physical is not None:
            if type(self.physical) is not PhysicalUnderlay:
                raise ValueError('Missing physical link identity')
            physical = IPv4Network(self.physical.subnet)
            if physical.overlaps(PRIVATE_POOL) or any(
                    link is not None and link.overlaps(physical)
                    for link in (nets.physical, nets.direct, nets.carrier, nets.applications)):
                raise ValueError('Physical network overlaps a gateway link')
        for link in (nets.physical, nets.direct, nets.carrier, nets.applications):
            if link is not None and (link.overlaps(upstream) or any(
                    address in link for _, address, _ in self.endpoints)):
                raise ValueError('Gateway link overlaps the uplink or a recovery destination')


def start_child(switcher, caller, source, settings, plan, reauthorize):
    """Run under the switcher's lock. This grants no transport or exit permits."""
    registry = switcher.registry
    journal, store = registry.journal, registry.store
    account = plan.account

    from .chain_inventory import require_current

    def check_plan():
        require_current(store, plan)
        if reauthorize is not None and reauthorize() != caller:
            raise PermissionError('The desktop caller changed during protected startup')
        if (not store._locked or registry.chain_plans.get(account.uid) is not plan
                or store.settings(account.name) != settings or settings.vpn_chain != plan.policy):
            raise ProviderUnavailable()

    command = NetworkCommand()
    if plan.physical is not None:
        forwarding_ready()
        if discover_underlay(command) != plan.physical:
            raise ProviderUnavailable()
    check_plan()
    lease = JournalChainNetwork.start(journal, store, account, source, accounts=switcher.accounts,
                                      sessions=switcher.sessions, command=command)
    dns = forwarder = policy = None
    try:
        if plan.physical is not None:
            # The transit namespace is still empty. JournalSession will
            # recapture the lease and verify it on every seat selection.
            JournalForwarding.start(journal, lease, plan.physical)
        _, path = lease.attach(plan.policy, plan.nets, plan.endpoints,
                               uid=plan.transport_uid, mark=plan.mark)
        dns = JournalDNS.start(journal, lease, DNSSeed(None, ()), accounts=switcher.accounts,
                               service_view='chain-applications')
        if plan.inventory_digest is not None:
            from .host_network_policy import HostNetworkPolicy
            policy = HostNetworkPolicy.start(journal, dns)
            dns.files.host_policy = policy
        dns.start_transports()
        if plan.inner_digest is not None:
            dns.start_inner(path, plan.inner_digest)
        elif plan.outer_digest is not None:
            dns.start_activation()
        forwarder = JournalForwarder.start(journal, dns, plan.dns)
        forwarder.publish(path)
        binding = forwarder.session_path(plan.policy)
        if binding is None or binding[0] != path:
            raise ProviderUnavailable()
        child = JournalSession.start(journal, dns, host_bus=policy is None, chain_forwarder=forwarder)
    except BaseException:
        # Keep every mutation receipt. Observer release is idempotent even
        # when the PAM preparation has already detached its own handles.
        if forwarder is not None:
            forwarder.release_handles()
        if dns is not None:
            dns.release_handles()
        lease.release_domains()
        if lease.network.fd is not None:
            os.close(lease.network.fd)
            lease.network.fd = None
        raise
    finally:
        if policy is not None:
            policy.release_handles()

    registry.profiles[child.token] = child

    def authorize_entry():
        check_plan()
        if (registry.profiles.get(child.token) is not child or child.closed
                or child.chain_forwarder is not forwarder or forwarder.session_path(plan.policy) != binding):
            raise ProviderUnavailable()
        return caller

    return child.enter(caller, reauthorize=authorize_entry)
