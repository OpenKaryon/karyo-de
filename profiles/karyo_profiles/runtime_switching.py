# SPDX-License-Identifier: GPL-3.0-or-later
"""Public stopped-child startup owned by the host's lifetime registry."""
import os

from .dns import discover_dns, supported_resolver_layout
from .cold_network import ColdNetwork, initial_seed
from .journal import JournalRetained
from .journal_dns import JournalDNS
from .journal_forwarding import JournalForwarding
from .journal_network import JournalNetwork
from .journal_network_service import JournalNetworkService
from .host_network_policy import HostNetworkPolicy,policy_loader_ready
from .journal_session import JournalSession
from .logind import SessionError
from .model import account_name
from .networks import NetworkCommand
from .runtime_policy import enabled, forwarding_ready
from .switching import DesktopStopped, ExistingSwitcher, ProviderUnavailable
from .graphical import GraphicalPending
from .user_manager import ManagerPending
from .underlay import discover_underlay
from .services import program_identity


class RuntimeSwitcher(ExistingSwitcher):
    def __init__(self, store, *, registry, accounts=None, sessions=None):
        super().__init__(store, accounts=accounts, sessions=sessions)
        if registry.store is not store:
            raise ValueError("The desktop runtime must share its registry configuration lock")
        self.registry = registry

    def _destination_guard(self, account, settings, destination):
        from .chain_admission import destination_guard
        return destination_guard(self.registry, account, settings, destination)

    def switch(self, caller, target, *, reauthorize=None):
        leaving = None
        with self.store.locked():
            if self.accounts.by_uid(caller.uid) != caller:
                raise PermissionError("The workspace caller changed")
            policy = self.store.settings(caller.name)
            if target != caller.name and policy.on_leave == "close":
                owned = [scope for scope in self.registry.profiles.values()
                         if scope.manager.account == caller and not scope.closed]
                if len(owned) != 1:
                    raise SessionError("Close-on-leave requires the captured child workspace session")
                leaving = owned[0]
                leaving.verify_consumers()
        try:
            result = super().switch(caller, target, reauthorize=reauthorize)
        except DesktopStopped:
            result = self.start(caller, target, reauthorize=reauthorize)
        if leaving is not None and result["changed"]:
            with self.store.locked():
                # Activate the destination first; never abandon the active seat.
                # Journal close intent before terminating only the captured login.
                leaving.update(pending="login-close")
                # The destination is already active. Poll must only retire the
                # source, even if close consumes its compositor pidfd before the
                # next tick; it must not attempt a second exit-driven return.
                self.registry.returned.add(leaving.token)
                try:
                    leaving.close()
                except (GraphicalPending, ManagerPending):
                    pass  # The existing host poll completes verified retirement.
        return result

    def start(self, caller, target, *, reauthorize=None):
        account_name(target)
        with self.store.locked():
            if reauthorize is not None and reauthorize() != caller:
                raise PermissionError("The desktop caller changed before startup")
            if self.accounts.by_uid(caller.uid) != caller:
                raise PermissionError("The authenticated desktop account changed")
            ownership = self.store.ownership()
            if target not in ownership.family(caller.name):
                raise PermissionError("Only a desktop in the caller's family may start")
            if not ownership.is_child(target):
                raise DesktopStopped("A stopped main desktop must be started by the login manager")
            selected = self.accounts.account(target)
            expiry, hashed = self.accounts.expiry_day(target), self.accounts.password_hash(target)
            if ((expiry is not None and expiry <= self.today()) or not hashed or hashed.startswith(("!", "*"))):
                raise PermissionError("The selected desktop account is locked or expired")
            values = self.sessions.all()
            source = self.single(values, caller, active=True)
            if any(value.name == target or value.uid == selected.uid for value in values):
                raise SessionError("The target login changed while preparing startup; retry selection")
            if any(record["account"]["uid"] == selected.uid
                   for record in self.registry.journal.snapshot()["profiles"]):
                raise JournalRetained("The desktop already has a retained runtime receipt")
            if not enabled():
                raise DesktopStopped("Private desktop startup has not been enabled by the administrator")

            settings = self.store.settings(target)
            if settings.vpn_chain is not None:
                from .chain_inventory import prepare_login, select
                from .chain_start import start_child
                settings = prepare_login(self.registry, selected, settings)
                plan = select(self.registry, selected, settings)
                if plan.account != selected or plan.policy != settings.vpn_chain:
                    raise ProviderUnavailable()
                return start_child(self, caller, source, settings, plan, reauthorize)
            forwarding_ready()
            supported_resolver_layout()
            program_identity('/usr/sbin/NetworkManager');policy_loader_ready()
            command = NetworkCommand()
            # DNS discovery performs several native calls. A single budget
            # bounds the whole inventory before any profile is allocated.
            seed = initial_seed(command, physical=discover_underlay, dns=discover_dns)
            if reauthorize is not None and reauthorize() != caller:
                raise PermissionError("The desktop caller changed before allocation")
            network = dns = scope = service = policy = provider = None
            try:
                network = JournalNetwork.start(self.registry.journal, self.store, selected, source,
                                               accounts=self.accounts, sessions=self.sessions, command=command)
                if seed.physical is None:
                    ColdNetwork.start(self.registry.journal, network)
                else:
                    JournalForwarding.start(self.registry.journal, network, seed.physical)
                dns = JournalDNS.start(self.registry.journal, network, seed, accounts=self.accounts,service_view='network-manager')
                service=JournalNetworkService.start(self.registry.journal,dns)
                policy=HostNetworkPolicy.start(self.registry.journal,dns)

                try:
                    scope = JournalSession.start(self.registry.journal, dns)
                    # Register before activation or observer release: failures
                    # must not orphan an acknowledged graphical session.
                    self.registry.profiles[scope.token] = scope
                finally:
                    # JournalSession captured its own provider observers. The
                    # preparation handle never owns a second running service.
                    if provider is not None:
                        provider.release_handles()
                return scope.enter(caller, reauthorize=reauthorize)
            except BaseException:
                if scope is None:
                    # Mutation receipts remain authoritative after any partial
                    # start. Closing observers never erases uncertain resources.
                    if dns is not None:
                        dns.release_handles()
                    if network is not None and network.network.fd is not None:
                        os.close(network.network.fd)
                        network.network.fd = None
                raise
            finally:
                if policy is not None:policy.release_handles()
                if service is not None:service.release_handles()
