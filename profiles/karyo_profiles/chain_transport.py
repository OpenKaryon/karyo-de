# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner-only bootstrap of a managed carrier and the isolated inner service."""
import threading
import time

from .networks import NetworkError
from .vpn_chain import OuterState, Transport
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


class TransportLease:
    """The host thread alone checks authority and changes paths.

    While that thread is performing synchronous activation and journal work,
    a bounded refresh loop can prolong only this exact bootstrap or attached
    generation. It cannot grant an exit, switch routes or authorize fallback.
    """
    def __init__(self, controller, path):
        self.controller = controller
        self.path = path
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.error = None
        self.until = time.clock_gettime(time.CLOCK_BOOTTIME) + 30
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
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        if self.stop.is_set() or now >= self.until:
            self.stop.set()
            return False
        self.until = now + 30
        return True

    def touch(self):
        with self.lock:
            return self._touch()

    def _run(self):
        try:
            while not self.stop.wait(.6):
                with self.lock:
                    if (self.stop.is_set() or time.clock_gettime(time.CLOCK_BOOTTIME) >= self.until
                            or not self.controller.renew_transport(self.path)):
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
        self.instance = None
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
        controller = self.network.controller
        path = controller.transition(binding[0], OuterState.STARTING, self.configure)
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
            path = self.lease.attach(self.configure, index)
            self.instance, self.index = instance, index
            self.forwarder.publish(path)

    def close(self):
        if self.lease is not None:
            self.lease.close()
            self.lease = None
