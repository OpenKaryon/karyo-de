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
from .journal_session import JournalSession, graphical_receipt
from .logind import SessionError
from .model import account_name
from .networks import NetworkCommand
from .runtime_policy import enabled, forwarding_ready
from .switching import DesktopStopped, ExistingSwitcher, ProviderUnavailable
from .graphical import GraphicalPending
from .user_manager import ManagerPending
from .underlay import discover_underlay
from .services import ServiceError, program_identity

READY_SECONDS = 20


class RuntimeSwitcher(ExistingSwitcher):
    def __init__(self, store, *, registry, accounts=None, sessions=None):
        super().__init__(store, accounts=accounts, sessions=sessions)
        if registry.store is not store:
            raise ValueError("The desktop runtime must share its registry configuration lock")
        self.registry = registry

    def _destination_guard(self, account, settings, destination):
        from .chain_admission import destination_guard
        guard = destination_guard(self.registry, account, settings, destination)
        self.destination = destination
        if not destination.active:
            for record in self.registry.journal.snapshot()["profiles"]:
                if record["account"]["uid"] != account.uid or "session" not in record:
                    continue
                scope = self.registry.profiles.get(record["token"])
                # logind can still list a login that is retiring, or whose
                # ownership was not (re)captured. Neither may own the seat.
                if (scope is None or scope.closed or record["token"] in self.registry.returned
                        or record["session"]["pending"] not in (None, "enter")
                        or scope.manager.account != account or scope.graph is None or scope.graph.closed
                        or scope.graph.identity.login.id != destination.id or scope.graph.vt != destination.vt):
                    raise SessionError("The selected desktop is still closing or recovering; retry selection")
        return guard

    def _child(self, name):
        owned = [scope for scope in self.registry.profiles.values()
                 if scope.manager.account.name == name and not scope.closed]
        if len(owned) > 1:
            raise SessionError("The selected desktop has ambiguous captured sessions")
        return owned[0] if owned else None

    def _acknowledge_entry(self, target):
        """Finish an interrupted entry now that its captured login owns the seat."""
        with self.store.locked():
            scope = self._child(target)
            if scope is None or self.registry.journal.record(scope.token)["session"]["pending"] != "enter":
                return
            receipt = graphical_receipt(scope.graph)
            if not self.read_same(self.destination, self.clock() + 2).active:
                raise SessionError("The selected desktop is no longer active")
            scope.update(pending=None, graphical=dict(receipt, entered=True))
            scope.graph.entered = True

    def _destination_ready(self, scope, result):
        """Return False while starting; raise if startup failed or lost the seat."""
        starting = result.get("starting", False)
        target = result["user"]
        if scope is None:
            if starting or not self.read_same(self.destination, self.clock() + 2).active:
                raise SessionError("The selected desktop is no longer active")
            return True
        if (self.registry.profiles.get(scope.token) is not scope or scope.closed
                or scope.token in self.registry.returned or scope.graph.closed
                or scope.graph.process.exited(scope.graph.pidfd)):
            raise SessionError("The selected desktop ended before it was ready")
        login = scope.graph.identity.login.id
        expected = (login, target, scope.manager.account.uid, result["vt"])
        current = self.sessions.get(login, timeout=1)
        if current is None or self.identity(current) != expected or not current.active:
            raise SessionError("The selected desktop lost the seat before it was ready")
        # An existing protected login was already locked before activation. A
        # fresh one must still prove that its startup lock engaged.
        protected = starting and self.store.settings(target).password != "none"
        if protected and not current.locked:
            return False
        try:
            if not scope.graph.compositor_ready():
                return False
        except (ServiceError, OSError):
            return False  # The entry process can exec during its inspection.
        current = self.read_same(current, self.clock() + 1)
        if not current.active:
            raise SessionError("The selected desktop lost the seat during verification")
        return current.locked or not protected

    def poll_leave(self, leaving, destination, result, deadline):
        """Check one transition per host tick without stalling unrelated workers."""
        with self.store.locked():
            if self.clock() >= deadline:
                raise TimeoutError("The destination did not become ready in time")
            if (self.registry.profiles.get(leaving.token) is not leaving
                    or leaving.closed or leaving.token in self.registry.returned
                    or self.store.settings(leaving.manager.account.name).on_leave != "close"):
                return
            if not self._destination_ready(destination, result):
                self.registry.pending_leave = (self, leaving, destination, result, deadline)
                return
            if self.clock() >= deadline:
                raise TimeoutError("The destination did not become ready in time")
            self._close_source(leaving)

    def _close_source(self, leaving):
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
        else:
            if result["changed"]:
                self._acknowledge_entry(target)
        if result["changed"]:
            # Only one destination can own this seat. Never replay a delayed
            # close across another switch, a lost session or a host restart.
            self.registry.pending_leave = None
            if leaving is not None:
                self.poll_leave(leaving, self._child(target), result, self.clock() + READY_SECONDS)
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
