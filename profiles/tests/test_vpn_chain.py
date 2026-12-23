# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
from pathlib import Path
import os
from ipaddress import IPv4Address, IPv4Network
import subprocess
import sys
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.chain_edits import ExitEdits
from karyo_profiles.chain_exit_watch import ExitWatch
from karyo_profiles.storage import ConfigStore
from karyo_profiles.vpn_chain import ChainPolicy, ExitBinding, OuterState, PathGeneration, Transport
from karyo_profiles.chain_transport import LateDirect, ManagedTransport, TransportLease, active_tun
from karyo_profiles.vpn_chain_controller import ChainController
from karyo_profiles.vpn_chain_kernel import InnerWatch, NetworkPin, OuterWatch, kernel_controller
from karyo_profiles.vpn_chain_topology import ChainNetworks, ChainSubnets
from karyo_profiles.networks import NetworkError
from karyo_profiles.vpn_chain_recovery import RecoveryGate
from karyo_profiles.vpn_chain_guard import CarrierGate, TransitGate
from karyo_profiles.vpn_chain_service import ServiceGate, Uplink


class ChainStartupTest(unittest.TestCase):
    def setUp(self):
        self.pins = tuple(NetworkPin(100 + n, (4, n + 1)) for n in range(4))
        self.roles = ChainNetworks(*self.pins)
        self.nets = ChainSubnets(*(IPv4Network(f'192.168.{n}.0/30') for n in range(1, 4)))
        self.policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit')

    def test_only_the_declared_attached_tun_can_receive_the_inner_service(self):
        base = {name: {'ifindex': i} for i, name in enumerate(('lo', 'eth0', 'service'), 1)}
        link = dict(ifindex=9, flags=['UP', 'LOWER_UP'],
                    linkinfo=dict(info_kind='tun', info_data=dict(type='tun', persist=False)))
        self.assertIsNone(active_tun(base, 'qa0'))
        self.assertIsNone(active_tun(dict(base, qa0=dict(link, flags=['UP'])), 'qa0'))
        self.assertEqual(active_tun(dict(base, qa0=link), 'qa0'), 9)
        for override in (dict(ifindex=2), dict(master='eth0'), dict(linkinfo={}),
                         dict(linkinfo=dict(info_kind='tun', info_data=dict(type='tap', persist=False))),
                         dict(linkinfo=dict(info_kind='tun', info_data=dict(type='tun', persist=True)))):
            with self.assertRaises(NetworkError):
                active_tun(dict(base, qa0=dict(link, **override)), 'qa0')
        with self.assertRaises(NetworkError):
            active_tun(dict(base, qa0=link, extra=link), 'qa0')

    def test_require_distinct_links_and_private_point_to_point_subnets(self):
        with self.assertRaises(ValueError):
            ChainNetworks(*self.pins[:3], self.pins[0])
        for block in (self.nets.physical, IPv4Network('192.168.10.0/24'), IPv4Network('127.0.0.0/30'),
                      IPv4Network('169.254.0.0/30'), IPv4Network('0.0.0.0/30')):
            with self.assertRaises(ValueError):
                replace(self.nets, direct=block)

    def test_preflight_happens_before_native_operations(self):
        with patch.object(ChainNetworks, '_inventory') as inspect:
            with self.assertRaises(ValueError):
                self.roles.start(replace(self.policy, outer_loss='direct-inner-only'), self.nets,
                                 (('tcp', IPv4Address('192.0.2.1'), 443),), uid=1000)
            for block in (self.nets.applications, self.nets.physical, self.nets.carrier):
                with self.assertRaises(ValueError):
                    self.roles.start(self.policy, self.nets, (('tcp', block[1], 443),), uid=1000)
            inspect.assert_not_called()

    def test_foreign_default_is_never_replaced(self):
        path = PathGeneration(self.policy, Transport.THROUGH_OUTER, 'a' * 32)
        with patch('karyo_profiles.vpn_chain_topology._ip',
                   return_value=b'[{"dev":"outer","gateway":"192.168.2.1","protocol":"static"}]') as ip:
            with self.assertRaises(NetworkError):
                self.roles.route(path, self.nets)
            self.assertEqual(ip.call_count, 1)
            self.assertIn('show', ip.call_args.args)


class KernelBindingTest(unittest.TestCase):
    def test_require_three_independent_captures(self):
        pin = NetworkPin(7, (4, 101))
        other = NetworkPin(9, (4, 102))
        for duplicate in (None, pin, NetworkPin(12, pin.identity), other):
            with self.assertRaises(ValueError):
                kernel_controller(None, None, None, applications=pin, inner=other, outer=duplicate)

    def test_reject_owner_and_wrong_namespace_type_before_spawn(self):
        for kind in ('net', 'mnt'):
            with open('/proc/thread-self/ns/' + kind, 'rb') as handle:
                info = os.fstat(handle.fileno())
                pin = NetworkPin(handle.fileno(), (info.st_dev, info.st_ino))
                with patch('os.getuid', return_value=0), patch('os.geteuid', return_value=0), \
                        patch('subprocess.run') as child, self.assertRaises(NetworkError):
                    pin._write(b'list tables')
                child.assert_not_called()
                self.assertEqual(os.fstat(handle.fileno()).st_ino, info.st_ino)

    def test_reject_invalid_batch_before_opening_a_descriptor(self):
        for data in (None, '', b'', b'a' * 16385):
            with self.assertRaises(ValueError):
                NetworkPin(99999, (4, 101))._write(data)

    def test_largest_recovery_set_fits_one_transaction(self):
        recovery = RecoveryGate(5, IPv4Address('192.0.2.1'),
                                tuple(('tcp', IPv4Address('192.168.100.200'), 65000 + i) for i in range(128)),
                                uid=1000)
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-group')
        path = PathGeneration(policy, Transport.THROUGH_OUTER, 'a' * 32)
        carrier = CarrierGate(path, 4, IPv4Address('198.51.100.1'), recovery.physical_index)
        batch = carrier.update(OuterState.UP, path, 8) + recovery.update(OuterState.UP)
        self.assertGreater(len(batch), 4096)
        self.assertLessEqual(len(batch), 16384)


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.start_controller()

    def start_controller(self, edits=None):
        self.events = []
        self.policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-group', 'direct-inner-only')
        self.path = PathGeneration(self.policy, Transport.BLOCKED, 'a' * 32)
        service = ServiceGate(TransitGate(self.path, 7, IPv4Address('192.0.2.2')),
                              Uplink(10, IPv4Address('198.51.100.1')), Uplink(11, IPv4Address('203.0.113.1')))
        carrier = CarrierGate(self.path, 4, service.carrier.address, 5)
        self.recovery = RecoveryGate(5, IPv4Address('192.0.2.1'),
                                     (('tcp', IPv4Address('203.0.113.1'), 443),), uid=1000)
        self.owner = ChainController(service, carrier, self.writer('service'), self.writer('carrier'),
                                     recovery=self.recovery)
        self.fail_once = None
        self.assertEqual(self.owner.install(edits=edits), self.path)
        self.events.clear()

    def writer(self, hop):
        def write(data):
            self.events.append((hop, data))
            if self.fail_once == hop:
                self.fail_once = None
                raise OSError('Simulated gateway error')
        return write

    def change(self, previous, state, policy=None, index=8):
        def configure(path):
            self.events.append(('routes', path.transport))
        return self.owner.transition(previous, state, configure, tunnel_index=index, policy=policy)

    def publish(self, path, members=('test-member',)):
        ticket = self.owner.begin_exit_change(path)
        assignment = self.owner.publish_exits(path, ticket, group='qa-group',
                                              members=frozenset(members), tunnel_index=9)
        return ExitBinding(path, 'qa-group', 'test-member', True, True, True, True, 9, assignment)

    def grants(self, path, proof):
        self.assertTrue(self.owner.renew(path, lambda: proof))
        return b'add element inet karyo_chain permit_' in self.events[-1][1]

    def test_late_poll_cannot_restart_bootstrap_after_suspend(self):
        lease = TransportLease(self.owner, self.path).start()
        try:
            with patch('karyo_profiles.chain_transport.time.clock_gettime', return_value=lease.until + 1):
                self.assertFalse(lease.touch())
                with self.assertRaises(NetworkError):
                    lease.attach(lambda path: None, 8)
            self.assertFalse(lease.touch())
        finally:
            lease.close()
        self.assertFalse(self.owner.renew_transport(self.path))

    def test_normal_retirement_is_not_a_renewal_failure(self):
        lease = TransportLease(self.owner, self.path).start()
        try:
            self.owner.retire()
            self.assertFalse(self.owner.renew_transport(self.path))
            lease.thread.join(3)
            self.assertFalse(lease.thread.is_alive())
        finally:
            lease.close()

    def test_silent_owner_stops_refreshing_an_attached_service(self):
        lease = TransportLease(self.owner, self.path).start()
        try:
            active = lease.attach(lambda path: None, 8)
            self.assertTrue(self.owner.renew_transport(active))
            lease.until = 0
            lease.thread.join(3)
            self.assertFalse(lease.thread.is_alive())
            self.assertFalse(self.owner.renew_transport(active))
            self.assertFalse(self.owner.renew(active))
        finally:
            lease.close()

    def test_release_cannot_close_a_new_authorization_with_a_stale_lease(self):
        lease = TransportLease(self.owner, self.path).start()
        try:
            attached = lease.attach(lambda path: None, 8)
            verified = self.change(attached, OuterState.UP)
            proof = self.publish(verified)
        finally:
            lease.close()
        self.assertTrue(self.grants(verified, proof))

    def test_stale_lease_start_does_not_close_the_current_transport(self):
        attached = self.change(self.path, OuterState.ATTACHED)
        with self.assertRaises(NetworkError):
            TransportLease(self.owner, self.path).start()
        self.assertTrue(self.owner.renew_transport(attached))

    def reporting(self, policy=None):
        self.enterContext(patch('karyo_profiles.chain_transport.boot_time', return_value=100))
        self.enterContext(patch('karyo_profiles.vpn_chain_controller._now', return_value=100))
        path = self.change(self.path, OuterState.STARTING, policy=policy)
        lease = TransportLease(self.owner, path).start()
        self.addCleanup(lease.close)
        self.assertIs(lease.path.transport, Transport.BLOCKED)
        return lease

    def test_confirmed_interruption_and_recovery_rotate_without_exit(self):
        lease = self.reporting()
        first = lease.report(lambda path: None, 8, OuterState.UP, 1, 98000000)
        self.assertIsNone(lease.report(self.fail, 8, OuterState.UP, 2, 99000000))
        self.assertIs(lease.path, first)
        lost = lease.report(lambda path: None, 8, OuterState.LOST, 3, 99000001)
        self.assertIs(lost.transport, Transport.DIRECT_INNER_ONLY)
        self.assertFalse(self.owner.renew(first))
        restored = lease.report(lambda path: None, 8, OuterState.UP, 4, 100000000)
        self.assertIs(restored.transport, Transport.THROUGH_OUTER)
        self.assertNotEqual(first, restored)
        self.assertFalse(self.owner.renew(lost))
        self.assertFalse(any(b'add element inet karyo_chain permit_' in data
                             for kind, data in self.events if kind == 'service'))

    def test_default_loss_does_not_open_a_direct_transport(self):
        lease = self.reporting(replace(self.policy, outer_loss='block'))
        lease.report(lambda path: None, 8, OuterState.UP, 1, 99000000)
        lost = lease.report(lambda path: None, 8, OuterState.LOST, 2, 100000000)
        self.assertIs(lost.transport, Transport.BLOCKED)

    def test_outage_without_online_and_late_heartbeats_do_not_change_routes(self):
        lease = self.reporting()
        with self.assertRaises(NetworkError):
            lease.report(self.fail, 8, OuterState.LOST, 1, 99000000)
        first = lease.report(lambda path: None, 8, OuterState.UP, 1, 99000000)
        for serial, stamp in ((1, 100000000), (2, 99000000), (2, 100000001)):
            with self.assertRaises(NetworkError):
                lease.report(self.fail, 8, OuterState.LOST, serial, stamp)
        self.assertIs(lease.path, first)
        self.assertTrue(lease.touch())
        self.assertEqual(lease.until, 107)
        with patch('karyo_profiles.chain_transport.boot_time', return_value=106):
            with self.assertRaises(NetworkError):
                lease.report(self.fail, 8, OuterState.LOST, 2, 102000000)
        with patch('karyo_profiles.chain_transport.boot_time', return_value=107):
            self.assertFalse(lease.touch())
            with self.assertRaises(NetworkError):
                lease.report(self.fail, 8, OuterState.LOST, 3, 107000000)
        lease.thread.join(3)
        self.assertFalse(self.owner.renew(first))

    def test_late_direct_transition_leaves_room_for_kernel_expiry(self):
        lease = self.reporting()
        lease.report(lambda path: None, 8, OuterState.UP, 1, 98000000)
        self.events.clear()
        with patch('karyo_profiles.vpn_chain_controller._now', return_value=103):
            with self.assertRaises(TimeoutError):
                lease.report(lambda path: None, 8, OuterState.LOST, 2, 100000000)
        self.assertFalse(any(b'add element inet karyo_chain transport_' in data
                             for kind, data in self.events if kind == 'service'))

    def fake_clock(self):
        clock = [100.0]
        for name in ('chain_transport.boot_time', 'vpn_chain_controller._now', 'chain_exit_watch._now'):
            self.enterContext(patch('karyo_profiles.' + name, side_effect=lambda: clock[0]))
        return clock

    def online(self, policy=None):
        """Report online at 100 without a background refresh thread."""
        self.enterContext(patch.object(TransportLease, '_run'))
        start = self.change(self.path, OuterState.STARTING, policy=policy)
        lease = TransportLease(self.owner, start).start()
        lease.report(lambda path: None, 8, OuterState.UP, 1, 100000000)
        self.events.clear()
        return lease

    def opened(self, kind):
        grant = b'add element inet karyo_chain ' + kind
        return any(grant in data for hop, data in self.events if hop == 'service')

    def test_late_loss_stays_blocked_until_a_fresh_heartbeat(self):
        clock = self.fake_clock()
        lease = self.online()
        client, item, request = Mock(), Mock(), 'a' * 32
        client.package.worker.declaration.resources.interfaces = ('tun0',)
        client.workers.live = {'worker': item}
        client.workers.record.return_value = {'request': request}
        carrier = ManagedTransport(client, Mock(policy=self.policy))
        carrier.network.controller = self.owner
        carrier.lease, carrier.instance, carrier.index, carrier.request = lease, 'worker', 8, request

        def dns():
            return True

        carrier.forwarder.publish.side_effect = lambda path: self.owner.application_dns(path, dns)

        def interrupted(serial, sent_us):
            carrier.report(item.context.origin, 'worker', request, serial, sent_us, 'interrupted')

        with patch('karyo_profiles.chain_transport._links'), \
                patch('karyo_profiles.chain_transport.active_tun', return_value=8):
            # 3.5 seconds old: a valid message past its direct access budget.
            clock[0] = 104.5
            interrupted(2, 101000000)
            blocked = lease.path
            self.assertIs(blocked.transport, Transport.BLOCKED)
            self.assertFalse(self.opened(b'transport_'))
            self.assertIs(carrier.lease, lease)
            self.assertEqual(lease.until, 109)
            self.owner.check_admission()
            self.assertIs(self.owner.session_path(self.policy, dns)[0], blocked)
            with self.assertRaises(ValueError):
                self.publish(blocked)
            self.assertTrue(self.owner.refresh_links(blocked))
            self.assertFalse(self.opened(b'transport_'))

            clock[0] = 105
            interrupted(3, 105000000)
            direct = lease.path
            self.assertIs(direct.transport, Transport.DIRECT_INNER_ONLY)
            self.assertTrue(self.opened(b'transport_'))
            self.assertFalse(self.owner.renew(blocked))
            clock[0] = 106
            interrupted(4, 106000000)
            self.assertIs(lease.path, direct)
        self.assertEqual([call.args[0] for call in carrier.network.roles.route.call_args_list], [blocked, direct])
        self.assertFalse(self.opened(b'permit_'))
        self.assertTrue(self.grants(direct, self.publish(direct)))

    def test_slow_direct_routes_fall_back_to_a_recoverable_blocked_path(self):
        clock = self.fake_clock()
        lease = self.online()
        modes = []

        def configure(path):
            modes.append(path.transport)
            if path.transport is Transport.DIRECT_INNER_ONLY:
                clock[0] += 3

        clock[0] = 102
        with self.assertRaises(LateDirect):
            lease.report(configure, 8, OuterState.LOST, 2, 102000000)
        self.assertEqual(modes, [Transport.DIRECT_INNER_ONLY, Transport.BLOCKED])
        self.assertIs(lease.path.transport, Transport.BLOCKED)
        self.assertFalse(self.opened(b'transport_'))
        with self.assertRaises(NetworkError):
            lease.report(self.fail, 8, OuterState.LOST, 2, 102000000)
        restored = lease.report(configure, 8, OuterState.UP, 3, 105000000)
        self.assertIs(restored.transport, Transport.THROUGH_OUTER)

    def test_late_loss_does_not_prolong_an_expired_lease(self):
        clock = self.fake_clock()
        lease = self.online()
        clock[0] = 104.5
        with self.assertRaises(LateDirect):
            lease.report(lambda path: None, 8, OuterState.LOST, 2, 101000000)
        clock[0] = 109
        with self.assertRaises(NetworkError):
            lease.report(self.fail, 8, OuterState.LOST, 3, 109000000)
        self.assertFalse(lease.touch())
        self.assertFalse(self.opened(b'transport_'))

    def test_slow_block_policy_never_grants_transport_on_repeated_loss(self):
        clock = self.fake_clock()
        lease = self.online(replace(self.policy, outer_loss='block'))

        def delayed_close(path):
            self.assertIs(path.transport, Transport.BLOCKED)
            clock[0] += 4

        clock[0] = 101
        path = lease.report(delayed_close, 8, OuterState.LOST, 2, 101000000)
        self.assertIs(path.transport, Transport.BLOCKED)
        self.assertIsNone(lease.report(self.fail, 8, OuterState.LOST, 3, 105000000))
        self.assertTrue(self.owner.refresh_links(path))
        self.assertFalse(self.opened(b'transport_'))
        self.assertFalse(self.opened(b'permit_'))

    def test_late_or_failed_transition_writes_still_end_the_lifetime(self):
        clock = self.fake_clock()
        lease = self.online()
        write = self.owner._write_service

        def slow(batch):
            write(batch)
            if b'add element inet karyo_chain transport_' in batch:
                clock[0] += 3

        clock[0] = 101
        with patch.object(self.owner, '_write_service', slow):
            with self.assertRaisesRegex(TimeoutError, 'Expired service update'):
                lease.report(lambda path: None, 8, OuterState.LOST, 2, 101000000)
        self.assertNotIn(b'add element', self.events[-2][1])
        with self.assertRaises(RuntimeError):
            self.owner.check_admission()

        self.start_controller()
        clock[0] = 100
        lease = self.online()
        clock[0] = 104.5
        self.fail_once = 'carrier'
        with self.assertRaises(OSError):
            lease.report(self.fail, 8, OuterState.LOST, 2, 101000000)
        self.assertFalse(self.opened(b'transport_'))
        with self.assertRaises(RuntimeError):
            self.owner.check_admission()

    def test_slow_first_exit_observation_only_requires_new_discovery(self):
        clock = self.fake_clock()
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        self.events.clear()

        def slow(row):
            clock[0] += 4
            return self.answer(row)

        with self.assertRaisesRegex(RuntimeError, 'No verified application exit'):
            self.watch(path, slow)
        self.assertFalse(self.opened(b'permit_'))
        self.assertTrue(self.owner.refresh_links(path))
        self.watch(path, self.answer).close()
        self.assertTrue(self.opened(b'permit_'))

    def test_late_exit_permit_write_still_ends_the_lifetime(self):
        clock = self.fake_clock()
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        proof = self.publish(path)
        write = self.owner._write_service

        def slow(batch):
            write(batch)
            clock[0] += 3

        with patch.object(self.owner, '_write_service', slow), self.assertRaises(TimeoutError):
            self.owner.renew_exit(path, proof.assignment, lambda: proof)
        with self.assertRaises(RuntimeError):
            self.publish(path)

    def test_worker_reacquisition_requires_a_new_online_report(self):
        lease = self.reporting()
        lease.report(lambda path: None, 8, OuterState.UP, 1, 98000000)
        direct = lease.report(lambda path: None, 8, OuterState.LOST, 2, 99000000)
        client = Mock()
        client.package.worker.declaration.resources.interfaces = ('tun0',)
        carrier = ManagedTransport(client, Mock(policy=self.policy))
        carrier.network.controller = self.owner
        carrier.forwarder.session_path.side_effect = lambda _: (self.owner._carrier.path, object())
        carrier.lease, carrier.instance, carrier.index = lease, 'existing', 8
        carrier.request = 'a' * 32
        carrier.bind('b' * 32)
        self.addCleanup(carrier.close)
        self.assertIsNone(carrier.instance)
        self.assertIsNone(carrier.index)
        self.assertTrue(lease.stop.is_set())
        self.assertIs(carrier.lease.path.transport, Transport.BLOCKED)
        self.assertFalse(self.owner.renew(direct))
        with self.assertRaises(NetworkError):
            carrier.lease.report(self.fail, 8, OuterState.LOST, 1, 100000000)
        self.assertIs(carrier.lease.report(lambda path: None, 8, OuterState.UP, 1, 100000000).transport,
                      Transport.THROUGH_OUTER)

    def test_managed_heartbeats_do_not_touch_application_sets(self):
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        ticket = self.owner.begin_exit_change(path)
        self.events.clear()
        self.assertTrue(self.owner.refresh_links(path))
        assignment = self.owner.publish_exits(path, ticket, group='qa-group',
                                               members=frozenset({'test-member'}), tunnel_index=9)
        proof = ExitBinding(path, 'qa-group', 'test-member', True, True, True, True, 9, assignment)

        def sample():
            self.assertTrue(self.owner.refresh_links(path))
            return proof

        self.assertTrue(self.owner.renew_exit(path, assignment, sample))
        self.assertTrue(self.owner.refresh_links(path))
        service = [data for role, data in self.events if role == 'service']
        self.assertEqual(len(service), 4)
        for data in (service[0], service[1], service[3]):
            self.assertNotIn(b'permit_', data)
            self.assertIn(b'add element inet karyo_chain transport_', data)
        self.assertIn(b'add element inet karyo_chain permit_', service[2])
        self.assertNotIn(b'transport_', service[2])

    def test_managed_observation_needs_current_dns_and_membership(self):
        path = self.change(self.path, OuterState.UP)
        proof = self.publish(path)
        self.assertFalse(self.owner.renew_exit(path, proof.assignment, self.fail))
        probe = Mock(return_value=True)
        self.owner.application_dns(path, probe)
        first = self.publish(path)
        second = self.publish(path)
        self.assertFalse(self.owner.renew_exit(path, first.assignment, self.fail))
        self.assertTrue(self.owner.renew_exit(path, second.assignment, lambda: second))
        probe.return_value = False
        self.assertFalse(self.owner.renew_exit(path, second.assignment, lambda: second))
        self.assertNotIn(b'add element', self.events[-1][1])
        self.assertFalse(self.owner.renew_exit(path, second.assignment, self.fail))
        self.assertTrue(self.owner.refresh_links(path))

    def test_late_exit_cannot_restart_a_replaced_or_closed_service(self):
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        proof = self.publish(path)

        def sample():
            nonlocal lost
            lost = self.change(path, OuterState.LOST)
            return proof

        lost = None
        self.assertFalse(self.owner.renew_exit(path, proof.assignment, sample))
        self.assertFalse(self.owner.refresh_links(path))
        self.assertTrue(self.owner.refresh_links(lost))
        self.assertFalse(self.owner.renew_exit(lost, proof.assignment, self.fail))
        self.owner.application_dns(lost, lambda: True)
        new = self.publish(lost)
        self.events.clear()
        self.assertTrue(self.owner.renew_exit(lost, new.assignment, lambda: new))
        self.assertEqual(len(self.events), 1)
        self.assertNotIn(b'transport_', self.events[0][1])
        self.owner.stop_outer(expected=lost)
        self.assertFalse(self.owner.refresh_links(lost))
        self.assertFalse(self.owner.renew_exit(lost, new.assignment, self.fail))

    def test_attached_tunnel_can_only_bootstrap_the_inner_service(self):
        self.assertTrue(self.owner.renew_transport(self.path))
        path = self.change(self.path, OuterState.ATTACHED)
        self.assertFalse(self.owner.renew_transport(self.path))
        self.events.clear()
        self.assertTrue(self.owner.renew_transport(path))
        self.assertIn(b'add element inet karyo_chain permit_', self.events[0][1])
        self.assertIn(b'add element inet karyo_chain transport_', self.events[-1][1])
        self.assertNotIn(b'add element inet karyo_chain permit_', self.events[-1][1])
        with self.assertRaises(ValueError):
            self.publish(path)
        # A disappearing device cannot grant direct access even when the
        # policy permits recovery after a confirmed carrier outage.
        lost = self.change(path, OuterState.LOST)
        self.assertIs(lost.transport, Transport.BLOCKED)
        self.assertFalse(self.owner.renew_transport(lost))

    def test_stale_transport_cannot_revoke_or_extend_verified_exit(self):
        attached = self.change(self.path, OuterState.ATTACHED)
        verified = self.change(attached, OuterState.UP)
        proof = self.publish(verified)
        self.events.clear()
        self.owner.stop_outer(expected=attached)
        for old in (attached, verified):
            self.assertFalse(self.owner.renew_transport(old))
        self.assertEqual(self.events, [])
        self.assertTrue(self.grants(verified, proof))

    def test_inner_process_exit_during_a_live_sample_retires_both_gates(self):
        with subprocess.Popen([sys.executable, '-c', 'input()'], stdin=subprocess.PIPE) as child:
            fd = os.pidfd_open(child.pid)
            try:
                watch = InnerWatch(self.owner, self.path, fd)
            finally:
                os.close(fd)
            try:
                live = self.change(self.path, OuterState.UP)
                direct = self.change(live, OuterState.LOST)
                proof = self.publish(direct)
                self.assertTrue(self.grants(direct, proof))
                self.events.clear()

                def late():
                    child.kill()
                    child.wait(3)
                    watch._thread.join(3)
                    self.assertFalse(watch._thread.is_alive())
                    return proof

                self.assertFalse(self.owner.renew(direct, late))
                self.assertEqual([hop for hop, _ in self.events], ['service', 'carrier'])
                self.assertIn(b'flush set inet karyo_chain transport_', self.events[0][1])
                self.assertIn(b'flush set inet karyo_chain recovery', self.events[1][1])
                self.assertTrue(all(b'add element' not in batch for _, batch in self.events))
                self.assertIsNone(self.owner.session_path(self.policy, lambda: True))
                with self.assertRaises(RuntimeError):
                    self.owner.renew(direct, lambda: proof)
                with self.assertRaises(RuntimeError):
                    self.change(direct, OuterState.UP)
            finally:
                watch.close()
            self.assertEqual(len(self.events), 2)

    def test_outer_process_loss_revokes_both_paths_without_authorizing_direct(self):
        for caller_exits in (True, False):
            with self.subTest(caller_exits=caller_exits), subprocess.Popen(
                    [sys.executable, '-c', 'input()'], stdin=subprocess.PIPE) as child:
                child_fd = os.pidfd_open(child.pid)
                other_fd = os.pidfd_open(os.getpid())
                try:
                    watch = OuterWatch(self.owner, child_fd, other_fd) if caller_exits else OuterWatch(
                        self.owner, other_fd, child_fd)
                finally:
                    os.close(child_fd)
                    os.close(other_fd)
                try:
                    path = self.change(self.path, OuterState.UP)
                    if not caller_exits:
                        path = self.change(path, OuterState.LOST)
                    def dns():
                        return True
                    self.owner.application_dns(path, dns)
                    proof = self.publish(path)
                    self.assertTrue(self.grants(path, proof))
                    self.events.clear()

                    def delayed():
                        child.kill()
                        child.wait(3)
                        watch._thread.join(3)
                        self.assertFalse(watch._thread.is_alive())
                        return proof

                    self.assertFalse(self.owner.renew(path, delayed))
                    self.assertEqual([hop for hop, _ in self.events], ['service', 'carrier'])
                    self.assertTrue(all(b'add element' not in batch for _, batch in self.events))
                    self.assertIn(b'flush set inet karyo_chain recovery', self.events[1][1])
                    self.path, _ = self.owner.session_path(self.policy, dns)
                    self.assertIs(self.path.transport, Transport.BLOCKED)
                    self.assertFalse(self.owner.renew(path))
                    self.path = self.change(self.path, OuterState.LOST)
                    self.assertIs(self.path.transport, Transport.BLOCKED)
                finally:
                    watch.close()

    def test_outer_stop_during_startup_revokes_recovery_and_stale_assignments(self):
        def current():
            return True
        self.owner.application_dns(self.path, current)
        self.assertTrue(self.owner.renew(self.path))
        self.events.clear()
        self.owner.stop_outer()
        self.assertIn(b'flush set inet karyo_chain recovery', self.events[-1][1])
        self.assertFalse(self.owner.renew(self.path))
        stopped, _ = self.owner.session_path(self.policy, current)
        self.assertIs(stopped.transport, Transport.BLOCKED)
        self.assertNotEqual(stopped, self.path)
        self.owner.stop_outer()
        self.assertEqual(len(self.events), 2)
        restarted = self.change(stopped, OuterState.STARTING)
        self.assertTrue(self.owner.renew(restarted))

    def test_failed_outer_withdrawal_cannot_reopen_the_previous_route(self):
        live = self.change(self.path, OuterState.UP)
        proof = self.publish(live)
        self.assertTrue(self.grants(live, proof))
        self.fail_once = 'carrier'
        with self.assertRaises(OSError):
            self.owner.stop_outer()
        with self.assertRaises(RuntimeError):
            self.owner.renew(live, lambda: proof)
        with self.assertRaises(RuntimeError):
            self.owner.stop_outer()

    def test_release_joins_inner_observer_without_stopping_the_daemon(self):
        fd = os.pidfd_open(os.getpid())
        try:
            watch = InnerWatch(self.owner, self.path, fd)
            with self.assertRaises(RuntimeError):
                InnerWatch(self.owner, replace(self.path), fd)
            watch.close()
            self.assertFalse(watch._thread.is_alive())
            os.fstat(fd)
        finally:
            os.close(fd)
        self.owner.retire()
        with self.assertRaises(RuntimeError):
            self.owner.check_admission()

    def test_already_exited_process_cannot_bind_a_transport(self):
        with subprocess.Popen([sys.executable, '-c', 'pass']) as child:
            fd = os.pidfd_open(child.pid)
            try:
                child.wait(3)
                with self.assertRaises(NetworkError):
                    InnerWatch(self.owner, self.path, fd)
            finally:
                os.close(fd)

    def test_failed_retirement_is_not_an_idempotent_success(self):
        self.fail_once = 'service'
        with self.assertRaises(OSError):
            self.owner.retire()
        with self.assertRaises(RuntimeError):
            self.owner.retire()

    def test_initial_service_start_is_bound_to_the_actual_closed_path(self):
        self.owner.check_service_start(self.path)
        with self.assertRaises(RuntimeError):
            self.owner.check_service_start(replace(self.path))
        new = self.change(self.path, OuterState.UP)
        for previous in (self.path, new):
            with self.assertRaises(RuntimeError):
                self.owner.check_service_start(previous)

    def test_seat_observations_do_not_open_a_closed_path_or_accept_republished_dns(self):
        path = self.path

        def healthy():
            return True

        self.assertIsNone(self.owner.session_path(path.policy, healthy))
        self.owner.application_dns(path, healthy)
        self.events.clear()
        before = self.owner.session_path(path.policy, healthy)
        self.assertIs(before[0], path)
        self.assertIsNone(self.owner.session_path(replace(path.policy, exit_group='stale'), healthy))
        self.assertIsNone(self.owner.session_path(path.policy, lambda: True))
        self.assertEqual(self.events, [])
        self.owner.application_dns(path, healthy)
        self.assertNotEqual(before, self.owner.session_path(path.policy, healthy))

        def withdrawn():
            self.owner.application_dns()
            return True

        self.owner.application_dns(path, withdrawn)
        self.assertIsNone(self.owner.session_path(path.policy, withdrawn))
        self.assertIsNone(self.owner.session_path(path.policy, healthy))
        self.assertFalse(any(b'add element' in batch for _, batch in self.events))

    def test_only_current_members_can_share_an_exit_device(self):
        path = self.change(self.path, OuterState.UP)
        proof = self.publish(path, ('test-member', 'backup'))
        self.assertTrue(self.grants(path, proof))
        self.assertTrue(self.grants(path, replace(proof, peer='backup')))
        self.assertFalse(self.grants(path, replace(proof, peer='unassigned')))
        self.assertFalse(self.grants(path, proof))
        proof = self.publish(path)
        self.assertFalse(self.grants(path, replace(proof, tunnel_index=14)))
        proof = self.publish(path)
        self.assertFalse(self.grants(path, replace(proof, assignment=None)))
        proof = self.publish(path)
        self.assertFalse(self.grants(path, replace(proof, assignment=replace(proof.assignment))))

    def test_exit_edit_blocks_discovery_across_carrier_and_dns_replacement(self):
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        previous = self.publish(path)
        self.assertTrue(self.grants(path, previous))
        self.events.clear()
        edit = self.owner.prepare_exit_edit(path)
        self.assertEqual(self.events, [('service', (
            'flush set inet karyo_chain permit_' + path.generation + '\n').encode())])
        self.assertFalse(self.owner.renew_exit(path, previous.assignment, self.fail))
        with self.assertRaises(ValueError):
            self.owner.prepare_exit_edit(path)
        self.assertTrue(self.owner.refresh_links(path))
        self.assertFalse(self.grants(path, previous))
        for state in (OuterState.LOST, OuterState.UP):
            path = self.change(path, state)
            self.owner.application_dns(path, lambda: True)
            self.assertTrue(self.owner.refresh_links(path))
            with self.assertRaises(ValueError):
                self.publish(path)
        for key in (None, object()):
            with self.assertRaises(ValueError):
                self.owner.finish_exit_edit(key)
        with self.assertRaises(ValueError):
            self.publish(path)
        self.events.clear()
        self.owner.finish_exit_edit(edit)
        self.assertFalse(self.events)
        self.assertFalse(self.grants(path, previous))
        current = self.publish(path)
        self.assertTrue(self.grants(path, current))
        second = self.owner.prepare_exit_edit(path)
        with self.assertRaises(ValueError):
            self.owner.finish_exit_edit(edit)
        with self.assertRaises(ValueError):
            self.publish(path)
        self.owner.finish_exit_edit(second)

    def watch(self, path, observe):
        ticket = self.owner.begin_exit_change(path)
        watch = ExitWatch.start(self.owner, path, ticket, group=self.policy.exit_group,
                                members=frozenset(('first', 'second')), tunnel_index=9, observe=observe)
        self.addCleanup(watch.close)
        return watch

    @staticmethod
    def answer(assignment, peer='first'):
        return ExitBinding(assignment.path, assignment.group, peer, True, True, True, True,
                           assignment.tunnel_index, assignment)

    def test_watch_does_not_refresh_transport_or_cancel_a_new_exit(self):
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        self.events.clear()
        watch = self.watch(path, self.answer)
        self.assertTrue(any(b'add element inet karyo_chain permit_' in data for _, data in self.events))
        self.assertTrue(all(name == 'service' and b'transport_' not in data for name, data in self.events))
        fresh = self.watch(path, lambda row: self.answer(row, 'second'))
        self.events.clear()
        watch.close()
        self.assertFalse(self.events)
        self.assertFalse(self.owner.renew_exit(path, watch.assignment, self.fail))
        fresh.close()
        self.assertEqual(self.events[-1], ('service', (
            'flush set inet karyo_chain permit_' + path.generation + '\n').encode()))

    def test_continuous_watch_accepts_another_member_then_revokes_on_loss(self):
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        peers = iter(('first', 'second', None))
        withdrawn = Event()
        write = self.owner._write_service

        def observe(row):
            peer = next(peers)
            return self.answer(row, peer) if peer else None

        def track(batch):
            write(batch)
            if b'add element' not in batch:
                withdrawn.set()

        watch = self.watch(path, observe)
        self.events.clear()
        with patch.object(self.owner, '_write_service', track):
            self.assertTrue(withdrawn.wait(4))
            watch.close()
        self.assertEqual(len(self.events), 2)
        self.assertIn(b'add element inet karyo_chain permit_', self.events[0][1])
        self.assertNotIn(b'add element', self.events[1][1])
        self.assertFalse(self.owner.renew_exit(path, watch.assignment, self.fail))
        self.assertTrue(self.owner.refresh_links(path))

    def test_watch_retires_before_joining_a_slow_read(self):
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        first, reading, release = Event(), Event(), Event()

        def sample(row):
            if first.is_set():
                reading.set()
                if not release.wait(5):
                    raise RuntimeError('No observer release')
            first.set()
            return self.answer(row)

        watch = self.watch(path, sample)
        self.assertTrue(reading.wait(3))
        self.events.clear()
        withdrawn = Event()
        original = self.owner.withdraw_assignment

        def revoke(assignment):
            if original(assignment):
                withdrawn.set()

        with patch.object(self.owner, 'withdraw_assignment', revoke):
            closer = Thread(target=watch.close)
            closer.start()
            try:
                self.assertTrue(withdrawn.wait(2))
                self.assertTrue(closer.is_alive())
                self.assertFalse(self.owner.renew_exit(path, watch.assignment, self.fail))
            finally:
                release.set()
                closer.join(3)
            self.assertFalse(closer.is_alive())
        self.assertEqual(self.events, [('service', (
            'flush set inet karyo_chain permit_' + path.generation + '\n').encode())])

    def test_missed_renewal_during_dns_check_requires_new_discovery(self):
        path = self.change(self.path, OuterState.UP)
        clock = [10.0]

        def dns():
            clock[0] += 1
            return True

        self.owner.application_dns(path, dns)
        binding = self.publish(path)
        with patch('karyo_profiles.vpn_chain_controller._now', side_effect=lambda: clock[0]):
            self.assertFalse(self.owner.renew_exit(path, binding.assignment, lambda: binding, continue_before=11))
        self.assertFalse(self.owner.renew_exit(path, binding.assignment, self.fail))
        self.assertTrue(self.owner.refresh_links(path))

    def test_initial_watch_rejection_does_not_retire_service(self):
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)

        def unavailable(row):
            raise OSError('Observation failed')

        for observer in (unavailable, lambda row: None, lambda row: self.answer(row, 'other')):
            with self.assertRaises(RuntimeError):
                self.watch(path, observer)
            self.assertTrue(self.owner.refresh_links(path))
        self.watch(path, self.answer).close()

    def edit_store(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='/root')))
        return ConfigStore(root / 'etc', root / 'legacy', root / 'run')

    @unittest.skipUnless(os.geteuid() == 0, 'Requires private profile storage')
    def test_restart_requires_reconciliation_even_with_a_new_path_and_resolver(self):
        store = self.edit_store()
        self.start_controller(ExitEdits(store, 1003))
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        previous = self.publish(path)
        self.assertTrue(self.grants(path, previous))
        edit = self.owner.prepare_exit_edit(path)
        self.owner.retire()
        with ExitEdits(store, 1003)._locked():
            other = ExitEdits(store, 1004)
            other.require_clear()
            other.finish(self.policy, other.claim(self.policy, recover=False))
            with self.assertRaises(BlockingIOError):
                ExitEdits(store, 1003).claim(self.policy, recover=True)

        # No controller object or volatile state is shared by the next login.
        self.start_controller(ExitEdits(store, 1003))
        path = self.change(self.path, OuterState.UP)
        self.owner.application_dns(path, lambda: True)
        self.assertFalse(self.owner.renew_exit(path, previous.assignment, self.fail))
        with self.assertRaises(ValueError):
            self.publish(path)
        with self.assertRaises(ValueError):
            self.owner.prepare_exit_edit(path)
        recovered = self.owner.recover_exit_edit(path)
        self.assertEqual(edit.operation, recovered.operation)
        self.assertNotEqual(edit.holder, recovered.holder)
        with self.assertRaises(ValueError):
            self.owner.finish_exit_edit(edit)
        with self.assertRaises(ValueError):
            ExitEdits(store, 1003).finish(self.policy, edit)
        with self.assertRaises(ValueError):
            self.publish(path)
        self.events.clear()
        self.owner.finish_exit_edit(recovered)
        self.assertFalse(self.events)
        self.assertFalse(self.grants(path, previous))
        self.assertTrue(self.grants(path, self.publish(path)))
        ExitEdits(store, 1003).require_clear()

    @unittest.skipUnless(os.geteuid() == 0, 'Requires private profile storage')
    def test_failed_edit_sync_never_acknowledges_or_reopens(self):
        edits = ExitEdits(self.edit_store(), 1003)
        self.start_controller(edits)
        path = self.change(self.path, OuterState.UP)
        self.assertTrue(self.grants(path, self.publish(path)))
        from karyo_profiles.storage import atomic_write

        def uncertain(*args, **kwargs):
            atomic_write(*args, **kwargs)
            raise OSError('Unknown durability')

        with patch('karyo_profiles.chain_edits.atomic_write', uncertain), self.assertRaises(OSError):
            self.owner.prepare_exit_edit(path)
        with self.assertRaises(ValueError):
            self.publish(path)
        recovered = self.owner.recover_exit_edit(path)
        with patch('karyo_profiles.chain_edits.os.unlink', side_effect=OSError), self.assertRaises(OSError):
            self.owner.finish_exit_edit(recovered)
        with self.assertRaises(ValueError):
            self.publish(path)
        self.owner.finish_exit_edit(recovered)
        self.assertTrue(self.grants(path, self.publish(path)))

    @unittest.skipUnless(os.geteuid() == 0, 'Requires private profile storage')
    def test_uncertain_edit_cannot_move_to_another_group_or_disappear_with_bad_metadata(self):
        edits = ExitEdits(self.edit_store(), 1003)
        edit = edits.claim(self.policy, recover=False)
        marker = edits.directory / edits.name
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            edits.claim(replace(self.policy, exit_group='other'), recover=True)
        recovered = edits.claim(replace(self.policy, outer_loss='block'), recover=True)
        self.assertEqual(edit.operation, recovered.operation)
        marker.write_bytes(b'{}')
        with self.assertRaises(ValueError):
            edits.claim(self.policy, recover=True)
        with self.assertRaises(ValueError):
            edits.require_clear()
        with self.assertRaises(ValueError):
            edits.finish(self.policy, recovered)
        self.assertEqual(marker.read_bytes(), b'{}')

    def test_exit_edit_rejects_late_discovery_and_inflight_observation(self):
        path = self.change(self.path, OuterState.UP)
        pending = self.owner.begin_exit_change(path)
        edit = self.owner.prepare_exit_edit(path)
        args = dict(group='qa-group', members=frozenset(('test-member',)), tunnel_index=9)
        for held in (True, False):
            if not held:
                self.owner.finish_exit_edit(edit)
            with self.assertRaises(ValueError):
                self.owner.publish_exits(path, pending, **args)
        self.owner.application_dns(path, lambda: True)
        binding = self.publish(path)

        def sample():
            edit = self.owner.prepare_exit_edit(path)
            self.owner.finish_exit_edit(edit)
            self.events.clear()
            return binding

        self.assertFalse(self.owner.renew_exit(path, binding.assignment, sample))
        self.assertFalse(self.events)

    def test_no_exit_edit_ack_on_wrong_lifetime_or_failed_withdrawal(self):
        path = self.change(self.path, OuterState.UP)
        with self.assertRaises(ValueError):
            self.owner.prepare_exit_edit(self.path)
        self.assertTrue(self.grants(path, self.publish(path)))
        self.fail_once = 'service'
        with self.assertRaises(OSError):
            self.owner.prepare_exit_edit(path)
        with self.assertRaises(RuntimeError):
            self.publish(path)

    def test_assignment_replacement_closes_even_on_same_path_group_and_device(self):
        path = self.change(self.path, OuterState.UP)
        old = self.publish(path)
        self.assertTrue(self.grants(path, old))
        self.events.clear()
        self.owner.begin_exit_change(path)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0][0], 'service')
        self.assertTrue(self.events[0][1].startswith(b'flush set inet karyo_chain permit_'))
        self.assertFalse(self.grants(path, old))
        current = self.publish(path)
        self.assertTrue(self.grants(path, current))
        self.assertFalse(self.grants(path, old))
        self.assertFalse(self.grants(path, current))

    def test_late_member_inventory_cannot_revive_a_withdrawn_exit(self):
        path = self.change(self.path, OuterState.UP)
        args = dict(group='qa-group', members=frozenset(('test-member',)), tunnel_index=9)
        stale = self.owner.begin_exit_change(path)
        fresh = self.owner.begin_exit_change(path)
        with self.assertRaises(ValueError):
            self.owner.publish_exits(path, stale, **args)
        self.owner.publish_exits(path, fresh, **args)
        with self.assertRaises(ValueError):
            self.owner.publish_exits(path, fresh, **args)
        for withdraw in (self.owner.application_dns, lambda: self.owner.renew(path)):
            stale = self.owner.begin_exit_change(path)
            withdraw()
            with self.assertRaises(ValueError):
                self.owner.publish_exits(path, stale, **args)
        stale = self.owner.begin_exit_change(path)
        replacement = self.change(path, OuterState.UP)
        with self.assertRaises(ValueError):
            self.owner.publish_exits(replacement, stale, **args)

    def test_publication_during_observation_and_invalid_replacements(self):
        path = self.change(self.path, OuterState.UP)
        old = self.publish(path)
        fresh = []

        def racing():
            fresh.append(self.publish(path))
            self.events.clear()
            return old

        self.assertFalse(self.owner.renew(path, racing))
        self.assertEqual(self.events, [])
        self.assertTrue(self.grants(path, fresh[0]))
        for bad in (dict(group='wrong'), dict(members=frozenset()), dict(members={'test-member'}),
                    dict(members=frozenset((None,))), dict(tunnel_index=7), dict(tunnel_index=10),
                    dict(tunnel_index=11), dict(tunnel_index=True)):
            proof = self.publish(path)
            args = dict(group='qa-group', members=frozenset(('test-member',)), tunnel_index=9)
            with self.assertRaises(ValueError):
                self.owner.publish_exits(path, self.owner.begin_exit_change(path), **(args | bad))
            self.assertFalse(self.grants(path, proof))
        self.owner.begin_exit_change(path)
        with self.assertRaises(ValueError):
            self.publish(self.path)
        self.fail_once = 'service'
        with self.assertRaises(OSError):
            self.publish(path)
        with self.assertRaises(RuntimeError):
            self.owner.renew(path)

    def test_order_and_refusal_of_late_renewals(self):
        path = self.change(self.path, OuterState.UP)
        self.assertEqual([hop for hop, _ in self.events], ['service', 'carrier', 'routes', 'carrier', 'service'])
        for idx in (0, 1):
            self.assertNotIn(b'add element', self.events[idx][1])
        self.assertNotIn(b'add element inet karyo_chain permit_', self.events[-1][1])
        proof = self.publish(path)
        self.assertTrue(self.owner.renew(path, lambda: proof))
        self.assertIn(b'add element inet karyo_chain permit_', self.events[-1][1])
        fallback = self.change(path, OuterState.LOST)
        self.assertIs(fallback.transport, Transport.DIRECT_INNER_ONLY)
        self.events.clear()
        self.assertFalse(self.owner.renew(path, lambda: proof))
        with self.assertRaises(ValueError):
            self.change(path, OuterState.UP)
        self.assertEqual(self.events, [])
        self.owner.renew(fallback, lambda: proof)
        self.assertNotIn(b'add element inet karyo_chain permit_', self.events[-1][1])
        self.owner.retire()
        with self.assertRaises(RuntimeError):
            self.owner.renew(fallback)

    def test_no_direct_start_stop_or_simultaneous_policy_change(self):
        start = self.change(self.path, OuterState.LOST)
        self.assertIs(start.transport, Transport.BLOCKED)
        live = self.change(start, OuterState.UP)
        stop = self.change(live, OuterState.STOPPED)
        self.assertIs(self.change(stop, OuterState.LOST).transport, Transport.BLOCKED)

    def test_fallback_must_be_authorized_before_loss(self):
        live = self.change(self.path, OuterState.UP, replace(self.policy, outer_loss='block'))
        lost = self.change(live, OuterState.LOST, self.policy)
        self.assertIs(lost.transport, Transport.BLOCKED)

    def test_pending_observation_cannot_undo_a_newer_decision(self):
        path = self.change(self.path, OuterState.UP)
        proof = self.publish(path)

        def stale():
            self.assertTrue(self.owner.renew(path))
            self.events.clear()
            return proof

        self.assertFalse(self.owner.renew(path, stale))
        self.assertEqual(self.events, [])

        proof = self.publish(path)

        def interrupted():
            self.change(path, OuterState.STOPPED)
            self.events.clear()
            return proof

        self.assertFalse(self.owner.renew(path, interrupted))
        self.assertEqual(self.events, [])

    def test_required_dns_is_live_and_scoped_to_one_transport_generation(self):
        self.owner.application_dns()
        path = self.change(self.path, OuterState.UP)
        proof = self.publish(path)
        grant = b'add element inet karyo_chain permit_'
        self.owner.renew(path, lambda: proof)
        self.assertNotIn(grant, self.events[-1][1])
        for result in (False, None, 1, True):
            self.owner.application_dns(path, lambda: result)
            self.assertNotIn(grant, self.events[-1][1])
            proof = self.publish(path)
            self.owner.renew(path, lambda: proof)
            self.assertEqual(grant in self.events[-1][1], result is True)
        fallback = self.change(path, OuterState.LOST)
        with self.assertRaises(ValueError):
            self.owner.application_dns(path, lambda: True)
        # A new valid assignment must still wait for this path's resolver.
        self.assertFalse(self.grants(fallback, self.publish(fallback)))
        self.owner.application_dns(fallback, lambda: True)
        self.assertTrue(self.grants(fallback, self.publish(fallback)))

    def test_replacing_a_zone_invalidates_an_inflight_exit_observation(self):
        path = self.change(self.path, OuterState.UP)

        def delayed():
            self.owner.application_dns()
            self.owner.application_dns(path, lambda: True)
            self.events.clear()
            return True

        self.owner.application_dns(path, delayed)
        proof = self.publish(path)
        self.assertFalse(self.owner.renew(path, lambda: proof))
        self.assertEqual(self.events, [])

    def test_withdrawal_closes_service_before_refreshing_carrier(self):
        path = self.change(self.path, OuterState.UP)
        self.events.clear()
        self.assertTrue(self.owner.renew(path))
        self.assertEqual([hop for hop, _ in self.events], ['service', 'carrier'])
        self.assertNotIn(b'add element inet karyo_chain permit_', self.events[0][1])

    def test_retirement_during_observation_does_not_reopen(self):
        path = self.change(self.path, OuterState.UP)
        self.events.clear()
        self.assertFalse(self.owner.renew(path, self.owner.retire))
        self.assertEqual([hop for hop, _ in self.events], ['service', 'carrier'])
        self.assertFalse(any(b'add element' in batch for _, batch in self.events))

    def test_stalled_observer_expires_before_publication(self):
        path = self.change(self.path, OuterState.UP)
        self.events.clear()
        proof = self.publish(path)
        with patch('karyo_profiles.vpn_chain_controller._now', side_effect=[100, 101, 110]):
            with self.assertRaises(TimeoutError):
                self.owner.renew(path, lambda: proof)
        self.assertFalse(any(b'add element inet karyo_chain permit_' in batch
                             for hop, batch in self.events if hop == 'service'))
        with self.assertRaises(RuntimeError):
            self.owner.renew(path)

    def test_observer_failure_stops_renewal(self):
        path = self.change(self.path, OuterState.UP)
        self.events.clear()

        def unavailable():
            raise OSError('Missing observation')

        with self.assertRaises(OSError):
            self.owner.renew(path, unavailable)
        self.assertEqual([hop for hop, _ in self.events], ['service', 'carrier'])
        with self.assertRaises(RuntimeError):
            self.owner.renew(path)

    def test_bootstrap_stop_and_retirement(self):
        self.owner.renew(self.path)
        self.assertIn(b'add element inet karyo_chain recovery', self.events[-1][1])
        self.assertNotIn(b'add element', self.events[-2][1])
        live = self.change(self.path, OuterState.UP)
        lost = self.change(live, OuterState.LOST)
        self.assertIn(b'add element inet karyo_chain recovery', self.events[-2][1])
        self.events.clear()
        stopped = self.change(lost, OuterState.STOPPED)
        self.owner.renew(stopped)
        self.owner.retire()
        self.assertFalse(any(b'add element' in batch for role, batch in self.events if role != 'routes'))
        self.assertIn(b'flush set inet karyo_chain recovery', self.events[-1][1])

    def test_no_reuse_of_endpoints_across_services(self):
        with self.assertRaises(ValueError):
            self.change(self.path, OuterState.UP, replace(self.policy, outer='org.example.Other'))
        self.assertIn(b'flush set inet karyo_chain recovery', self.events[-1][1])

    def test_bounded_recovery_identity(self):
        for change in (dict(uid=None), dict(uid=0), dict(mark=1), dict(uid=None, mark=0),
                       dict(endpoints=()), dict(endpoints=self.recovery.endpoints * 2),
                       dict(endpoints=(('tcp', self.recovery.source, 443),)),
                       dict(endpoints=(('tcp', IPv4Address('127.0.0.1'), 443),)),
                       dict(endpoints=(('tcp', IPv4Address('203.0.113.1'), True),))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(self.recovery, **change)

    def test_partial_transition_poisoning(self):
        self.fail_once = 'carrier'
        with self.assertRaises(OSError):
            self.change(self.path, OuterState.UP)
        self.assertNotIn('routes', [hop for hop, _ in self.events])
        self.assertEqual([hop for hop, _ in self.events[-2:]], ['service', 'carrier'])
        with self.assertRaises(RuntimeError):
            self.owner.renew(self.path)

    def test_physical_outer_never_reaches_configuration(self):
        with self.assertRaises(ValueError):
            self.change(self.path, OuterState.UP, index=5)
        self.assertNotIn('routes', [hop for hop, _ in self.events])


class VPNChainTest(unittest.TestCase):
    def setUp(self):
        self.data = dict(outer='org.example.Outer', inner='org.example.Inner', exit_group='group-1')
        self.strict = ChainPolicy.parse(self.data)
        self.fallback = replace(self.strict, outer_loss='direct-inner-only')
        self.path = PathGeneration(self.strict, Transport.THROUGH_OUTER, 'a' * 32)
        self.proof = ExitBinding(self.path, 'group-1', 'peer-1', exclusive=True, private_dns=True,
                                 ipv4_protected=True, ipv6_protected=True, tunnel_index=9)

    def test_unsafe_interface_revokes_the_previous_permit(self):
        gate = TransitGate(self.path, 7, IPv4Address('192.0.2.2'))
        for index in (None, True, 0, 1, 7, '9', 2**31):
            evidence = replace(self.proof, tunnel_index=index)
            self.assertEqual(gate.update(OuterState.UP, evidence), gate.close())
        self.assertNotEqual(gate.update(OuterState.UP, self.proof), gate.close())
        with self.assertRaises(ValueError):
            gate.replace_path(self.path)

    def test_service_never_authorizes_either_uplink_as_an_exit(self):
        apps = TransitGate(self.path, 7, IPv4Address('192.0.2.2'))
        carrier = Uplink(10, IPv4Address('198.51.100.1'))
        direct = Uplink(11, IPv4Address('203.0.113.1'))
        gate = ServiceGate(apps, carrier, direct)
        with self.assertRaises(ValueError):
            ServiceGate(apps, carrier, replace(direct, index=carrier.index))
        with self.assertRaises(ValueError):
            ServiceGate(apps, carrier, replace(direct, address=carrier.address))
        for index in (7, 10, 11):
            false_exit = replace(self.proof, tunnel_index=index)
            self.assertEqual(gate.update(OuterState.UP, false_exit), gate.update(OuterState.UP))
        self.assertNotEqual(gate.update(OuterState.UP, self.proof), gate.update(OuterState.UP))
        self.assertEqual(gate.update(OuterState.LOST, self.proof), gate.close())
        path = PathGeneration(self.fallback, Transport.DIRECT_INNER_ONLY, 'b' * 32)
        new, batch = gate.replace_path(path)
        self.assertLessEqual(max(len(batch), len(gate.install())), 4096)
        evidence = replace(self.proof, path=path)
        missing = replace(new, direct=None)
        self.assertEqual(missing.update(OuterState.LOST, evidence), missing.close())
        self.assertEqual(new.update(OuterState.UP, evidence), new.close())
        self.assertNotEqual(new.update(OuterState.LOST, evidence), new.update(OuterState.LOST))

    def test_carrier_never_grants_physical_forwarding(self):
        gate = CarrierGate(self.path, 7, IPv4Address('192.0.2.2'), 9)
        for index in (None, 1, 7, 9):
            self.assertEqual(gate.update(OuterState.UP, self.path, index), gate.close())
        self.assertNotEqual(gate.update(OuterState.UP, self.path, 11), gate.close())
        changed = replace(self.path, generation='b' * 32)
        self.assertEqual(gate.update(OuterState.UP, changed, 11), gate.close())
        self.assertEqual(gate.update(OuterState.LOST, self.path, 11), gate.close())
        path = PathGeneration(self.fallback, Transport.DIRECT_INNER_ONLY, 'b' * 32)
        fallback = replace(gate, path=path)
        for state in OuterState:
            self.assertEqual(fallback.update(state, path, 11), fallback.close())

    def test_strict_by_default(self):
        for state in (*OuterState, None, 'up'):
            expected = (Transport.THROUGH_OUTER if state in (OuterState.ATTACHED, OuterState.UP)
                        else Transport.BLOCKED)
            self.assertIs(self.strict.transport(state), expected)
            self.assertEqual(self.path.permits_internet(state, self.proof), state is OuterState.UP)
        with self.assertRaises(ValueError):
            replace(self.path, transport=Transport.DIRECT_INNER_ONLY)

    def test_fallback_is_transport_only_and_never_implicit(self):
        for state in (OuterState.STARTING, OuterState.STOPPED, None, 'lost'):
            self.assertIs(self.fallback.transport(state), Transport.BLOCKED)
        mode = self.fallback.transport(OuterState.LOST)
        self.assertIs(mode, Transport.DIRECT_INNER_ONLY)
        direct = PathGeneration(self.fallback, mode, 'b' * 32)
        for observation in (None, self.proof, {'connected': True}):
            self.assertFalse(direct.permits_internet(OuterState.LOST, observation))
        fresh = replace(self.proof, path=direct)
        self.assertTrue(direct.permits_internet(OuterState.LOST, fresh))
        self.assertFalse(direct.permits_internet(OuterState.UP, fresh))
        recovered = replace(direct, transport=Transport.THROUGH_OUTER, generation='c' * 32)
        self.assertFalse(recovered.permits_internet(OuterState.UP, fresh))

    def test_failover_within_the_selected_group(self):
        second = replace(self.proof, peer='peer-2')
        self.assertTrue(self.path.permits_internet(OuterState.UP, second))
        for peer in ('', '*', None, 'a' * 129):
            self.assertFalse(self.path.permits_internet(OuterState.UP, replace(second, peer=peer)))

    def test_wrong_exit_and_ambiguous_routes(self):
        for group in ('', 'group-2', 'GROUP-1', None):
            self.assertFalse(self.path.permits_internet(OuterState.UP, replace(self.proof, exit_group=group)))
        for key in ('exclusive', 'private_dns', 'ipv4_protected', 'ipv6_protected'):
            for bad in (False, None, 1, 'true'):
                observation = replace(self.proof, **{key: bad})
                self.assertFalse(self.path.permits_internet(OuterState.UP, observation))

    def test_no_reuse_across_path_generations(self):
        for changed in (replace(self.path, generation='b' * 32),
                        replace(self.path, policy=self.fallback),
                        replace(self.path, transport=Transport.BLOCKED)):
            self.assertFalse(changed.permits_internet(OuterState.UP, self.proof))
        closed = replace(self.path, transport=Transport.BLOCKED)
        self.assertFalse(closed.permits_internet(OuterState.STOPPED, replace(self.proof, path=closed)))

    def test_malformed_configuration_never_downgrades(self):
        for changes in (dict(outer_loss='allow'), dict(outer_loss=None), dict(direct=True),
                        dict(exit_peer='peer-1'), dict(inner=self.data['outer']), dict(exit_group=''), dict(exit_group='*'),
                        dict(exit_group='a' * 129), dict(inner='/usr/bin/other')):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ChainPolicy.parse({**self.data, **changes})
        for key in self.data:
            with self.assertRaises(ValueError):
                ChainPolicy.parse({k: v for k, v in self.data.items() if k != key})
