# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner-only bootstrap of a managed carrier and the isolated inner service."""
import threading
import time

from .networks import NetworkError
from .vpn_chain import OuterState, Transport
from .vpn_chain_guard import LEASE_SECONDS
from .vpn_chain_topology import _links


def active_tun(links, name):
    """Only the declared nonpersistent TUN may receive inner packets."""
    base = {'lo', 'eth0', 'service'}
    if name in base or set(links) - {name} != base:
        raise NetworkError('Unexpected outer transport links')
    if name not in links:
        return None
    row = links[name]
    kind = row.get('linkinfo', {})
    details = kind.get('info_data', {})
    index = row.get('ifindex')
    if (kind.get('info_kind') != 'tun' or details.get('type') != 'tun'
            or details.get('persist') is not False or 'master' in row
            or type(index) is not int or not 1 < index < 2**31
            or any(links[port]['ifindex'] == index for port in base)):
        raise NetworkError('The declared carrier is not a private temporary tunnel')
    return index if {'UP', 'LOWER_UP'} <= set(row['flags']) else None


REPORT_LIFETIME = 8
REPORT_MAX_AGE = 4
# Reserve a whole kernel lease plus the maximum synchronous nft write.
# A stalled owner must not keep granting direct access up to the instant
# when the client is allowed to disarm its guard after a lost stop reply.
WRITE_MARGIN = LEASE_SECONDS + 2


def boot_time():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class LateDirect(TimeoutError):
    """The loss was recorded on a blocked path, without direct access."""


class TransportLease:
    """The host thread alone checks authority and changes paths.

    While that thread is performing synchronous activation and journal work,
    a bounded refresh loop can prolong only the current transport
    generation. It cannot grant an exit, switch routes or authorize fallback.
    After the first online report only the client may extend its deadline.
    """
    def __init__(self, controller, path):
        self.controller = controller
        self.path = path
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.error = None
        self.until = boot_time() + 30
        self.reported = None
        self.serial = self.sent_us = 0
        self.thread = threading.Thread(target=self._run, name='carrier-refresh', daemon=True)

    def start(self):
        try:
            if not self.controller.renew_transport(self.path):
                raise NetworkError('Carrier bootstrap no longer belongs to this launch')
            self.thread.start()
        except BaseException:
            self.controller.stop_outer(expected=self.path)
            raise
        return self

    def _touch(self):
        now = boot_time()
        if self.stop.is_set() or now >= self.until:
            self.stop.set()
            return False
        if self.reported is None:
            self.until = now + 30
        return True

    def touch(self):
        with self.lock:
            return self._touch()

    def _run(self):
        try:
            while not self.stop.wait(.6):
                with self.lock:
                    if self.stop.is_set() or boot_time() >= self.until:
                        break
                    if self.reported is None:
                        if not self.controller.renew_transport(self.path):
                            break
                    elif (self.path.transport is Transport.DIRECT_INNER_ONLY
                          and self.until - boot_time() <= WRITE_MARGIN):
                        continue
                    elif not self.controller.refresh_links(self.path):
                        # Carrier health cannot create, renew or cancel a
                        # separate exit observation on the same path.
                        break
        except Exception as exc:
            self.error = exc
        finally:
            self.stop.set()
            with self.lock:
                try:
                    self.controller.stop_outer(expected=self.path)
                except Exception as exc:
                    self.error = exc

    def attach(self, configure, index):
        with self.lock:
            if not self._touch() or self.path.transport is not Transport.BLOCKED:
                raise NetworkError('Lost the original carrier bootstrap')
            self.path = self.controller.transition(self.path, OuterState.ATTACHED,
                                                   configure, tunnel_index=index)
            return self.path

    def settled(self, state):
        """A loss recorded too late for direct access needs a fresh report."""
        return state is self.reported and self.path.transport is self.path.policy.transport(state)

    def report(self, configure, index, state, serial, sent_us):
        """Accept only a fresh observation for the captured tunnel.

        The caller holds the store lock. Network credentials and the
        application exit decision are never supplied by this operation.
        LateDirect leaves this lease usable on its new blocked path.
        """
        with self.lock:
            now = boot_time()
            observed = sent_us / 1_000_000
            if (self.stop.is_set() or now >= self.until or not now - REPORT_MAX_AGE < observed <= now
                    or sent_us <= self.sent_us or serial <= self.serial
                    or state not in (OuterState.UP, OuterState.LOST)
                    or self.reported is None and state is not OuterState.UP):
                raise NetworkError('Stale or unexpected carrier observation')
            self.until = observed + REPORT_LIFETIME
            self.serial, self.sent_us = serial, sent_us
            if self.settled(state):
                return None

            def route(path):
                configure(path)
                # Direct service permits have a stricter deadline checked by
                # the controller. A blocked path never receives a permit.
                stale_outer = (path.transport is Transport.THROUGH_OUTER
                               and boot_time() >= observed + REPORT_MAX_AGE)
                if self.stop.is_set() or stale_outer:
                    raise NetworkError('Expired transport transition')

            direct = self.path.policy.transport(state) is Transport.DIRECT_INNER_ONLY
            self.path = self.controller.transition(self.path, state, route,
                                                   tunnel_index=index if state is OuterState.UP else None,
                                                   permit_before=self.until - WRITE_MARGIN if direct else None)
            self.reported = state
            if direct and self.path.transport is Transport.BLOCKED:
                raise LateDirect('Direct transport requires a fresh loss report')
            return self.path

    def close(self):
        self.stop.set()
        self.thread.join(8)
        if self.thread.is_alive() or self.error is not None:
            raise NetworkError('Could not confirm carrier withdrawal') from self.error


class ManagedTransport:
    def __init__(self, client, plan):
        self.client, self.plan = client, plan
        child = client.child
        self.network = child.network.network
        self.forwarder = child.chain_forwarder
        self.inner = child.dns.inner_service
        self.index = None
        self.instance = self.request = None
        self.lease = None
        self.name, = client.package.worker.declaration.resources.interfaces

    def configure(self, path):
        self.network.roles.route(path, self.plan.nets)

    def start(self):
        client, plan = self.client, self.plan
        binding = self.forwarder.session_path(plan.policy)
        if (binding is None or binding[0].transport is not Transport.BLOCKED
                or self.inner is None or self.inner.definition.digest != plan.inner_digest
                or plan.transport_uid != client.manager.account.uid
                or plan.outer_digest != client.package.digest or client.workers.live):
            raise NetworkError('The transport requires a closed matching desktop')
        self.inner.verify()
        self._begin(binding[0])

    def bind(self, request):
        if self.lease is None or not self.lease.touch():
            raise NetworkError('Lost the carrier bootstrap')
        if self.request is not None:
            # Even a reacquisition of the same worker is a fresh association.
            # Withdraw the old generation before returning the new descriptor.
            self.close()
            binding = self.forwarder.session_path(self.plan.policy)
            if binding is None or binding[0].transport is not Transport.BLOCKED:
                raise NetworkError('Could not rebind the carrier')
            self.instance = self.index = None
            self._begin(binding[0])
        self.request = request

    def _begin(self, previous):
        controller = self.network.controller
        path = controller.transition(previous, OuterState.STARTING, self.configure)
        try:
            self.forwarder.publish(path)
            self.lease = TransportLease(controller, path).start()
        except BaseException:
            controller.stop_outer(expected=path)
            raise

    def poll(self):
        if self.lease is None:
            return
        try:
            self._observe()
        except BaseException:
            self.close()
            raise

    def _observe(self):
        client = self.client
        if not self.lease.touch():
            self.close()
            return
        from .chain_inventory import require_current
        from .switching import ProviderUnavailable
        try:
            require_current(client.registry.store, self.plan)
        except ProviderUnavailable:
            self.close()
            return
        if (client.registry.chain_plans.get(self.plan.account.uid) is not self.plan
                or client.child.dns.inner_service is not self.inner
                or client.child.chain_forwarder is not self.forwarder
                or client.registry.store.settings(self.plan.account.name).vpn_chain != self.plan.policy):
            raise NetworkError('Carrier configuration changed')
        if not client.workers.live:
            if self.instance is not None:
                self.close()
            return

        (instance, item), = client.workers.live.items()
        if (item.control is None or not item.control.committed or item.control.retiring
                or item.declaration != client.package.worker or client.workers.watch is None
                or item.deadline is not None or client.workers.record(instance)['phase'] is not None):
            self.close()
            return
        if self.request is not None and client.workers.record(instance)['request'] != self.request:
            self.close()
            return
        index = active_tun(_links(self.network.roles.outer), self.name)
        if self.instance is not None:
            if (self.instance, self.index) != (instance, index):
                self.close()
                return
        elif index is not None:
            # Publication follows authenticated commit. A listener, a
            # process name, or a status line cannot establish a tunnel.
            item.control.verify_view()
            client.current(active=False)
            self.inner.verify()
            if active_tun(_links(self.network.roles.outer), self.name) != index:
                self.close()
                return
            # Capturing a TUN does not prove that the client has authenticated
            # or armed its guard. Keep the inner route closed until online.
            self.instance, self.index = instance, index

    def report(self, origin, instance, request, serial, sent_us, phase):
        client = self.client
        item = client.workers.live.get(instance)
        if (not client.registry.store._locked or self.lease is None or item is None
                or item.context is None or item.context.origin is not origin
                or self.request != request or client.workers.record(instance)['request'] != request):
            raise PermissionError('Missing active carrier association')
        try:
            item.context.verify(require_active=False)
            if phase == 'stopped':
                self.close()
                return
            if phase not in ('online', 'interrupted') or self.instance != instance or self.index is None:
                raise NetworkError('No attached transport')
            state = OuterState.UP if phase == 'online' else OuterState.LOST
            if not self.lease.settled(state):
                client.package.verify()
                item.control.verify_view()
                self.inner.verify()
                item.context.verify(require_active=False)
                if active_tun(_links(self.network.roles.outer), self.name) != self.index:
                    raise NetworkError('The reported tunnel changed')
            try:
                path = self.lease.report(self.configure, self.index, state, serial, sent_us)
            except LateDirect:
                # The loss is accepted. The client's next heartbeat can confirm
                # it in time, so keep the resolver on the blocked generation.
                path = self.lease.path
            if path is not None:
                self.forwarder.publish(path)
            if not self.lease.touch():
                raise NetworkError('The reported path expired')
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.lease is not None:
            self.lease.close()
            self.lease = None
