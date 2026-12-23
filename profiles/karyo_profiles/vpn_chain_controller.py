# SPDX-License-Identifier: GPL-3.0-or-later
"""Serialize the two gateway transactions for one captured network lifetime.

Only the network owner can issue events. It supplies two bound nft writers
that revalidate their namespace before each synchronous operation and raise
on failure. A new controller always starts closed. Never reconstruct a live
permit from persisted readiness data.
"""
from dataclasses import replace
from threading import Lock
import time
from uuid import uuid4

from .chain_edits import ExitEdits
from .vpn_chain import ExitAssignment, OuterState, PathGeneration, Transport
from .vpn_chain_guard import CarrierGate, LEASE_SECONDS
from .vpn_chain_service import ServiceGate
from .vpn_chain_recovery import RecoveryGate


_UNCERTAIN_EDIT = object()


def _now():
    # Include suspended time on the Linux owner.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class ChainController:
    def __init__(self, service, carrier, write_service, write_carrier, *, recovery):
        if not isinstance(service, ServiceGate) or not isinstance(carrier, CarrierGate):
            raise ValueError('Missing gateway pair')
        if service.applications.path != carrier.path or service.carrier.address != carrier.source:
            raise ValueError('Carrier does not match the service')
        if carrier.path.transport is not Transport.BLOCKED:
            raise ValueError('Initial path must be closed')
        if not isinstance(recovery, RecoveryGate) or recovery.physical_index != carrier.physical_index:
            raise ValueError('Recovery requires the captured physical link')
        self._recovery = recovery
        self._service = service
        self._carrier = carrier
        self._write_service = write_service
        self._write_carrier = write_carrier
        self._lock = Lock()
        self._state = OuterState.STARTING
        self._index = None
        self._ticket = None
        self._ready = self._closed = False
        self._retained = False
        self._assignment = self._pending_exit = None
        # An administrative edit spans transport and resolver generations.
        self._exit_edit = None
        self._dns_required = False
        self._dns_probe = self._dns_revision = None

    def install(self, *, edits=None):
        """Install both empty tables before enabling links or starting processes."""
        with self._lock:
            if self._ready or self._retained:
                raise RuntimeError('Gateway pair already used')
            if edits is not None and not isinstance(edits, ExitEdits):
                raise ValueError('Expected workspace exit edit storage')
            self._edits = edits
            self._retained = True
            self._write_service(self._service.install())
            self._write_carrier(self._carrier.install() + self._recovery.install())
            self._ready = True
            self._retained = False
            return self._carrier.path

    def check_admission(self):
        """A blocked path is safe for login. An unowned one is not."""
        with self._lock:
            self._require_active()

    def check_service_start(self, path):
        with self._lock:
            self._require_active()
            if (self._carrier.path is not path or self._state is not OuterState.STARTING
                    or self._ticket is not None or path.transport is not Transport.BLOCKED):
                raise RuntimeError('Transport startup requires the original closed gateway')

    def session_path(self, policy, probe):
        """Observe the transport and resolver generations without issuing permits.

        Even a closed path is usable for local applications. Do not equate
        a retained graph or a stale DNS process with a live workspace.
        """
        with self._lock:
            if self._closed:
                return None
            self._require_active()
            path = self._carrier.path
            observed, revision = self._dns_probe, self._dns_revision
            if (path.policy != policy or not self._dns_required or observed is None
                    or observed != probe):
                return None
        if observed() is not True:
            return None
        with self._lock:
            if self._closed:
                return None
            self._require_active()
            if (self._carrier.path is path and self._dns_probe is observed
                    and self._dns_revision is revision):
                return path, revision
            return None

    def _withdraw_exit(self):
        self._ticket = self._assignment = self._pending_exit = None
        try:
            self._write_service(self._service.applications.close())
        except BaseException:
            self._close_both()
            raise

    def prepare_exit_edit(self, path):
        """Close the application gate and suspend discovery before a policy edit.

        Only the trusted writer may keep this local handle. A failed write
        cannot acknowledge withdrawal. Leave the hold in place on an unknown
        remote outcome, including a lost reply. No automatic expiry.
        """
        return self._claim_edit(path, recover=False)

    def recover_exit_edit(self, path):
        """Reclaim a pending operation after restart. Reconcile before finishing."""
        return self._claim_edit(path, recover=True)

    def _claim_edit(self, path, *, recover):
        with self._lock:
            self._require_active()
            if recover and self._edits is None:
                raise ValueError('Missing persistent edit storage')
            retry = recover and self._exit_edit is _UNCERTAIN_EDIT
            if self._carrier.path is not path or (self._exit_edit is not None and not retry):
                raise ValueError('Stale path or an exit edit already in progress')
            self._withdraw_exit()
            # Even an uncertain write must leave this controller blocked.
            if self._edits is None:
                self._exit_edit = object()
            else:
                self._exit_edit = _UNCERTAIN_EDIT
                self._exit_edit = self._edits.claim(path.policy, recover=recover)
            return self._exit_edit

    def finish_exit_edit(self, edit):
        """After reconciliation, allow fresh discovery. Never restore a grant."""
        with self._lock:
            self._require_active()
            if edit is None or edit is _UNCERTAIN_EDIT or edit is not self._exit_edit:
                raise ValueError('Missing or obsolete exit edit')
            if self._edits is not None:
                self._edits.finish(self._carrier.path.policy, edit)
            self._exit_edit = None

    def begin_exit_change(self, path):
        """Close before asynchronous discovery of a stable assignment.

        Keep both the returned ticket and the eventual assignment inside the
        trusted owner. A withdrawal can simply discard the new ticket.
        """
        with self._lock:
            self._require_active()
            if self._exit_edit is not None:
                raise ValueError('An exit edit is in progress')
            if path != self._carrier.path or self._state is OuterState.ATTACHED:
                raise ValueError('Missing a verified path for this exit assignment')
            self._withdraw_exit()
            if self._edits is not None:
                self._edits.require_clear()
            self._pending_exit = object()
            return self._pending_exit

    def publish_exits(self, path, ticket, *, group, members, tunnel_index):
        """Publish the exclusively controlled service's confirmed membership.

        Each ticket can be used once. Another change or a new transport or
        resolver invalidates outstanding discovery. A fresh observation is
        still required to authorize application traffic.
        """
        with self._lock:
            self._require_active()
            if (self._exit_edit is not None or path != self._carrier.path
                    or ticket is None or ticket is not self._pending_exit):
                raise ValueError('Missing or obsolete exit publication')
            self._pending_exit = self._ticket = None
            assignment = ExitAssignment(path, group, members, tunnel_index)
            service = self._service
            if (tunnel_index in (service.carrier.index, service.applications.app_index)
                    or service.direct is not None and tunnel_index == service.direct.index):
                raise ValueError('The exit cannot be a workspace link')
            self._assignment = assignment
            return assignment

    def withdraw_assignment(self, assignment):
        """Revoke only the caller's publication, even during an in-flight sample."""
        with self._lock:
            if self._closed or assignment is None or self._assignment is not assignment:
                return False
            self._require_active()
            self._withdraw_exit()
            return True

    def application_dns(self, path=None, probe=None):
        """Require a live private resolver for this and all subsequent paths.

        With no arguments withdraw the current view before changing any DNS
        units. A new probe is valid only for the supplied transport generation.
        Publishing a probe never opens the path by itself.
        """
        if (path is None) != (probe is None) or probe is not None and not callable(probe):
            raise ValueError('Expected a generation and a DNS observer together')
        with self._lock:
            self._require_active()
            if path is not None and path != self._carrier.path:
                raise ValueError('Obsolete application DNS generation')
            self._withdraw_exit()
            self._dns_required = True
            self._dns_probe = probe
            self._dns_revision = object()

    def _require_active(self):
        if self._retained or not self._ready:
            raise RuntimeError('Gateway pair requires a fresh network lifetime')

    def _close_both(self):
        # A failed transaction can have an uncertain outcome. Stop all future
        # renewals, close both known sets and retain the network for cleanup.
        # If a replacement did commit, its sets were empty on creation.
        self._retained = True
        self._ticket = self._assignment = self._pending_exit = None
        try:
            self._write_service(self._service.close())
        finally:
            self._write_carrier(self._carrier.close() + self._recovery.close())

    def _refresh_carrier(self, path):
        forward = self._carrier.update(self._state, path, self._index)
        self._write_carrier(forward + self._recovery.update(self._state))

    def _apply(self, binding, deadline):
        self._refresh_carrier(self._carrier.path)
        if _now() >= deadline:
            raise TimeoutError('Expired carrier update')
        self._write_service(self._service.update(self._state, binding))
        if _now() >= deadline:
            raise TimeoutError('Expired service update')

    def _rotate(self, path, state, configure, tunnel_index):
        """Move the routes under a new generation. The service stays closed."""
        service, batch = self._service.replace_path(path)
        self._write_service(batch)
        self._service = service
        self._write_carrier(self._carrier.replace_path(path) + self._recovery.close())
        self._carrier = replace(self._carrier, path=path)
        mode = path.transport
        if mode is Transport.THROUGH_OUTER:
            if self._carrier.update(state, path, tunnel_index) == self._carrier.close():
                raise ValueError('Invalid outer tunnel')
        elif mode is Transport.DIRECT_INNER_ONLY and service.direct is None:
            raise ValueError('Direct service link unavailable')
        self._state = state
        self._index = tunnel_index if mode is Transport.THROUGH_OUTER else None
        configure(path)
        self._refresh_carrier(path)

    def transition(self, previous, state, configure, *, tunnel_index=None, policy=None, permit_before=None):
        """Rotate both generations before the owner changes any routes.

        Call configure(new_path) while both links are closed. It must not
        reenter the controller. After configuration only the service can
        bootstrap. The caller must renew using the new generation.

        If the deadline expires before the service permit is issued, return
        a blocked path that a fresh report can replace. This may require a
        second configure call. A late permit write ends the lifetime.
        """
        with self._lock:
            self._require_active()
            if previous != self._carrier.path:
                raise ValueError('Obsolete transport event')
            self._ticket = self._assignment = self._pending_exit = None
            self._dns_probe = None
            try:
                current = previous.policy
                if state is OuterState.LOST and (
                        self._state not in (OuterState.UP, OuterState.LOST)
                        or policy is not None and policy != current):
                    state = OuterState.STOPPED
                if not isinstance(state, OuterState):
                    state = OuterState.STOPPED
                chosen = current if policy is None else policy
                if (chosen.outer, chosen.inner) != (current.outer, current.inner):
                    raise ValueError('Changing services requires a fresh network lifetime')

                def expired():
                    return permit_before is not None and _now() >= permit_before

                mode = Transport.BLOCKED if expired() else chosen.transport(state)
                path = PathGeneration(chosen, mode, uuid4().hex)
                self._rotate(path, state, configure, tunnel_index)
                if mode is not Transport.BLOCKED and expired():
                    # Every write so far is confirmed and none opened the service.
                    path = PathGeneration(chosen, Transport.BLOCKED, uuid4().hex)
                    self._rotate(path, state, configure, tunnel_index)
                self._write_service(self._service.update(state))
                if path.transport is not Transport.BLOCKED and expired():
                    raise TimeoutError('Expired service update')
                return path
            except BaseException:
                self._close_both()
                raise

    def renew(self, path, observe=None):
        """Collect fresh exit evidence outside the lock. None withdraws access.

        Each observation belongs to a single attempt. A newer attempt or
        transition invalidates every earlier callback, including on the
        same path. Slow observations cannot extend a kernel permit.
        """
        return self._renew(path, observe, None)

    def renew_exit(self, path, assignment, observe, *, continue_before=None):
        """Sample a current exclusive assignment without extending service access.

        A managed session needs its own live DNS probe. Only the trusted
        inventory owner can supply the assignment and the local observer.
        """
        if assignment is None or not callable(observe):
            raise ValueError('Missing exit authorization or observation')
        return self._renew(path, observe, assignment, continue_before)

    def _renew(self, path, observe, expected, continue_before=None):
        with self._lock:
            self._require_active()
            if path != self._carrier.path:
                return False
            if expected is not None and (expected is not self._assignment or not self._dns_required
                                         or self._dns_probe is None):
                return False
            if observe is None:
                # A withdrawal must commit before another sampler can start.
                self._ticket = self._assignment = self._pending_exit = None
                try:
                    self._write_service(self._service.update(self._state, None))
                    self._refresh_carrier(path)
                except BaseException:
                    self._close_both()
                    raise
                return True
            assignment = self._assignment
            dns_required, probe = self._dns_required, self._dns_probe
            ticket = self._ticket = object()
            deadline = _now() + LEASE_SECONDS

        try:
            binding = observe()
            if assignment is None or not assignment.allows(binding):
                binding = None
            if binding is not None and dns_required and (probe is None or probe() is not True):
                binding = None
        except BaseException:
            with self._lock:
                if ticket is self._ticket:
                    self._close_both()
            raise

        with self._lock:
            if ticket is not self._ticket:
                return False
            self._ticket = None
            try:
                now = _now()
                if (expected is not None and now >= deadline
                        or continue_before is not None and not now < continue_before):
                    # A sleeping observer or slow resolver cannot bridge a
                    # missed renewal or authorize a first one. Nothing was
                    # written for this sample. Require a new discovery instead.
                    self._withdraw_exit()
                    return False
                if now >= deadline:
                    raise TimeoutError('Expired gateway observation')
                if not path.permits_internet(self._state, binding):
                    self._assignment = binding = None
                if expected is not None:
                    self._write_service(self._service.forwarding(self._state, binding))
                    if _now() >= deadline:
                        raise TimeoutError('Expired forwarding update')
                    return binding is not None
                self._apply(binding, deadline)
            except BaseException:
                self._close_both()
                raise
            return True

    def refresh_links(self, path):
        """Keep the live service route without touching an independent exit lease."""
        with self._lock:
            if self._closed:
                return False
            self._require_active()
            if self._carrier.path is not path or self._state not in (OuterState.UP, OuterState.LOST):
                return False
            try:
                self._write_service(self._service.transport(self._state))
                self._refresh_carrier(path)
            except BaseException:
                self._close_both()
                raise
            return True

    def renew_transport(self, path):
        """Refresh only bootstrap and transport. Never prolong another decision."""
        with self._lock:
            if self._closed:
                return False
            self._require_active()
            if (self._carrier.path is not path
                    or self._state not in (OuterState.STARTING, OuterState.ATTACHED)):
                return False
            try:
                self._refresh_carrier(path)
                self._write_service(self._service.update(self._state))
            except BaseException:
                self._close_both()
                raise
            return True

    def stop_outer(self, *, expected=None):
        """Revoke both paths on loss of the client or its worker.

        The outer owner may disappear on deliberate disconnect or revocation.
        Neither is evidence for a direct transition. Keep the application
        resolver observation and the local session usable while disconnected.
        """
        with self._lock:
            if self._closed or expected is not None and self._carrier.path is not expected:
                return
            self._require_active()
            if self._state is OuterState.STOPPED:
                return
            self._ticket = self._assignment = self._pending_exit = None
            try:
                path = PathGeneration(self._carrier.path.policy, Transport.BLOCKED, uuid4().hex)
                service, batch = self._service.replace_path(path)
                self._write_service(batch)
                self._service = service
                self._write_carrier(self._carrier.replace_path(path) + self._recovery.close())
                self._carrier = replace(self._carrier, path=path)
                self._state, self._index = OuterState.STOPPED, None
                self._dns_revision = object()
            except BaseException:
                self._close_both()
                raise

    def retire(self):
        """Close both paths before tearing down either namespace."""
        with self._lock:
            # The process watcher and the normal owner may race. Only a
            # confirmed close is idempotent. An uncertain write stays retained.
            if self._closed:
                return
            self._require_active()
            self._ready = False
            self._dns_probe = None
            self._close_both()
            self._closed = True
