# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles import chain_start as start
from karyo_profiles.model import DesktopSettings
from karyo_profiles.vpn_chain import ChainPolicy
from karyo_profiles.vpn_chain_dns import ChainDNS
from karyo_profiles.vpn_chain_topology import ChainSubnets
from test_switching import HOME, WORK


class ChainDependenciesTest(unittest.TestCase):
    def test_dead_or_replaced_transport_cannot_renew_the_original_publication(self):
        def unit():
            handle = Mock(closed=False, pidfd=9)
            handle.process.exited.return_value = False
            return handle

        dns = Mock()
        dns.services.bus, dns.services.resolver = unit(), unit()
        dns.transports = {'outer': Mock(), 'inner': Mock()}
        for observer in dns.transports.values():
            observer.services.bus, observer.services.resolver = unit(), unit()
        original = dns.inner_service.scope.unit = unit()
        channel = dns.activation.unit = unit()
        with patch("karyo_profiles.journal_forwarder.ForwarderUnit", return_value=unit()), \
                patch("karyo_profiles.journal_forwarder._listeners", return_value=True) as listeners:
            forwarder = start.JournalForwarder(Mock(), dns)
            self.assertTrue(forwarder._live())
            dns.activation.unit = unit()
            channel.closed = True
            self.assertFalse(forwarder._live())
            channel.closed = False
            dns.transports['outer'].services.bus.closed = True
            self.assertFalse(forwarder._live())
            dns.transports['outer'].services.bus.closed = False
            dns.inner_service.scope.unit = unit()

            def died_during_probe(pid):
                original.process.exited.return_value = True
                return True

            listeners.side_effect = died_during_probe
            self.assertFalse(forwarder._live())
            self.assertFalse(forwarder._live())


class ChainStartTest(unittest.TestCase):
    def setUp(self):
        self.policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa')
        nets = ChainSubnets(*(IPv4Network(f'10.20.{n}.0/30') for n in range(1, 4)))
        dns = ChainDNS('workspace.test', IPv4Address('198.51.100.4'), ())
        self.plan = start.ChainLaunch(WORK, self.policy, nets, dns,
                                      (('tcp', IPv4Address('192.0.2.9'), 54321),))
        self.settings = DesktopSettings(vpn='chain', vpn_chain=self.policy)
        self.switcher = Mock()
        self.registry = self.switcher.registry
        self.registry.chain_plans = {WORK.uid: self.plan}
        self.registry.profiles = {}
        self.registry.store.settings.return_value = self.settings
        self.registry.store._locked = True
        self.lease = self.begin(start.JournalChainNetwork)
        self.lease.network.fd = 19
        self.controller, self.path = Mock(), object()
        self.lease.attach.return_value = self.controller, self.path
        self.dns = self.begin(start.JournalDNS)
        self.forwarder = self.begin(start.JournalForwarder)
        self.forwarder.session_path.return_value = self.path, object()
        self.child = self.begin(start.JournalSession)
        self.child.closed = False
        self.child.chain_forwarder = self.forwarder
        self.authorize = Mock(return_value=HOME)
        self.close_fd = self.start_patch(start.os, 'close')

    def start_patch(self, obj, name):
        handle = patch.object(obj, name)
        self.addCleanup(handle.stop)
        return handle.start()

    def begin(self, cls):
        return self.start_patch(cls, 'start').return_value

    def launch(self):
        return start.start_child(self.switcher, HOME, Mock(), self.settings, self.plan, self.authorize)

    def test_validate_recovery_links_before_allocation(self):
        plan = self.plan
        fallback = replace(self.policy, outer_loss='direct-inner-only')
        full = replace(plan.nets, direct=IPv4Network('10.20.4.0/30'))
        for invalid in [dict(policy=fallback), dict(nets=full), dict(endpoints=()),
                        dict(endpoints=(('tcp', plan.nets.applications[1], 443),)),
                        dict(nets=replace(plan.nets, carrier=start.DesktopAddress.for_uid(WORK.uid).subnet)),
                        dict(mark=0), dict(inner_digest='bad'), dict(inner_digest=True)]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                replace(plan, **invalid)
        self.assertIsNone(replace(plan, policy=fallback, nets=full, mark=35).transport_uid)

    def select_physical(self):
        physical = start.PhysicalUnderlay('eth0', 2, '192.0.2.2', 30, '192.0.2.1', 0)
        self.plan = replace(self.plan, physical=physical)
        self.registry.chain_plans[WORK.uid] = self.plan
        self.start_patch(start, 'forwarding_ready')
        self.physical = self.start_patch(start, 'discover_underlay')
        self.physical.return_value = physical
        self.forward = self.start_patch(start.JournalForwarding, 'start')
        return physical

    def test_ambiguous_or_replaced_physical_link_prevents_allocation(self):
        physical = self.select_physical()
        for address, gateway in [('10.20.1.1', '10.20.1.2'), ('10.231.0.1', '10.231.0.2')]:
            with self.assertRaises(ValueError):
                replace(self.plan, physical=replace(physical, address=address, gateway=gateway))
        self.physical.return_value = replace(physical, index=3)
        with self.assertRaises(start.ProviderUnavailable):
            self.launch()
        start.JournalChainNetwork.start.assert_not_called()
        self.forward.assert_not_called()

    def test_physical_lease_before_downstream_and_no_dns_inheritance(self):
        physical = self.select_physical()
        self.forward.side_effect = lambda *args: self.lease.attach.assert_not_called()
        self.launch()
        self.forward.assert_called_once_with(self.registry.journal, self.lease, physical)
        self.lease.attach.assert_called_once()
        self.assertEqual(start.JournalDNS.start.call_args.args[2], start.DNSSeed(None, ()))
        self.controller.renew.assert_not_called()

    def test_service_uses_the_captured_path_before_starting_any_application(self):
        self.plan = replace(self.plan, inner_digest='c' * 64)
        self.registry.chain_plans[WORK.uid] = self.plan

        def stop(path, digest):
            self.dns.start_transports.assert_called_once_with()
            self.assertIs(path, self.path)
            self.assertEqual(digest, self.plan.inner_digest)
            raise RuntimeError('No service')

        self.dns.start_inner.side_effect = stop
        with self.assertRaisesRegex(RuntimeError, 'No service'):
            self.launch()
        start.JournalSession.start.assert_not_called()
        self.controller.renew.assert_not_called()
        self.dns.release_handles.assert_called_once_with()

    def test_forwarding_failure_never_attaches_or_starts_pam(self):
        self.select_physical()
        self.forward.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            self.launch()
        self.lease.attach.assert_not_called()
        start.JournalSession.start.assert_not_called()
        self.close_fd.assert_called_once_with(19)

    def test_no_session_when_plan_replaced_before_allocation(self):
        self.registry.chain_plans[WORK.uid] = replace(self.plan)
        with self.assertRaises(start.ProviderUnavailable):
            self.launch()
        start.JournalChainNetwork.start.assert_not_called()

    def test_entry_checks_live_publication_without_renewal(self):
        def enter(caller, *, reauthorize):
            self.assertIs(self.registry.profiles[self.child.token], self.child)
            self.assertEqual(reauthorize(), caller)
            self.assertEqual(reauthorize(), caller)
            return True

        self.child.enter.side_effect = enter
        self.assertTrue(self.launch())
        self.lease.attach.assert_called_once_with(self.policy, self.plan.nets, self.plan.endpoints,
                                                 uid=WORK.uid, mark=None)
        start.JournalDNS.start.assert_called_once_with(
            self.registry.journal, self.lease, start.DNSSeed(None, ()),
            accounts=self.switcher.accounts, service_view='chain-applications')
        self.dns.start_transports.assert_called_once_with()
        start.JournalSession.start.assert_called_once_with(
            self.registry.journal, self.dns, host_bus=True, chain_forwarder=self.forwarder)
        self.controller.renew.assert_not_called()
        self.assertEqual(self.authorize.call_count, 3)

    def test_republished_dns_during_entry_leaves_child_registered(self):
        def enter(caller, *, reauthorize):
            reauthorize()
            self.forwarder.session_path.return_value = self.path, object()
            reauthorize()

        self.child.enter.side_effect = enter
        with self.assertRaises(start.ProviderUnavailable):
            self.launch()
        self.assertIs(self.registry.profiles[self.child.token], self.child)
        self.forwarder.release_handles.assert_not_called()
        self.close_fd.assert_not_called()

    def test_missing_dns_before_pam_drops_observers_only(self):
        self.forwarder.session_path.return_value = None
        with self.assertRaises(start.ProviderUnavailable):
            self.launch()
        start.JournalSession.start.assert_not_called()
        self.forwarder.release_handles.assert_called_once_with()
        self.dns.release_handles.assert_called_once_with()
        self.lease.release_domains.assert_called_once_with()
        self.close_fd.assert_called_once_with(19)
        self.assertIsNone(self.lease.network.fd)
        self.lease.close.assert_not_called()
        self.assertFalse(self.registry.profiles)

    def test_no_double_close_after_pam_failure(self):
        def fail(*args, **kwargs):
            self.lease.network.fd = None
            raise RuntimeError()

        start.JournalSession.start.side_effect = fail
        with self.assertRaises(RuntimeError):
            self.launch()
        self.close_fd.assert_not_called()
        self.assertFalse(self.registry.profiles)
