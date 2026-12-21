# SPDX-License-Identifier: GPL-3.0-or-later
import contextlib
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles import runtime_switching as runtime
from karyo_profiles.journal import JournalRetained
from karyo_profiles.logind import SessionError
from karyo_profiles.switching import DesktopStopped
from test_switching import HOME, WORK, Accounts, Sessions, Store


class RuntimeSwitchTest(unittest.TestCase):
    def setup(self):
        self.store = Store()
        self.accounts = Accounts()
        self.sessions = Sessions(self.store)
        del self.sessions.rows["w2"]
        self.registry = Mock(store=self.store, profiles={})
        self.registry.returned = set()
        self.registry.journal.snapshot.return_value = {"profiles": []}
        self.switcher = runtime.RuntimeSwitcher(self.store, registry=self.registry,
                                               accounts=self.accounts, sessions=self.sessions)
        self.events = []
        self.network = Mock(token="owned")
        self.network.network.fd = 23
        self.dns = Mock()
        self.provider = Mock()
        self.network_service,self.policy=Mock(),Mock()
        self.scope = Mock(token="owned")
        self.scope.enter.return_value = {"user": "work", "vt": 8, "starting": True, "changed": True}
        self.patches = contextlib.ExitStack()
        self.addCleanup(self.patches.close)
        for name, result in (("enabled", True), ("forwarding_ready", None),
                             ("supported_resolver_layout", "stub-resolv.conf"),
                             ("program_identity",None),("policy_loader_ready",None),
                             ("discover_underlay", "physical"), ("discover_dns", __import__("types").SimpleNamespace(physical="physical"))):
            self.patches.enter_context(patch.object(runtime, name, return_value=result))
        for name, result in (("JournalNetwork", self.network), ("ColdNetwork", Mock()), ("JournalForwarding", Mock()),
                             ("JournalDNS", self.dns),("JournalNetworkService",self.network_service),
                             ("HostNetworkPolicy",self.policy),("JournalSession", self.scope)):
            def start(*args, _name=name, _result=result, **kwargs):
                self.assertTrue(self.store.held)
                self.events.append(_name)
                return _result
            self.patches.enter_context(patch.object(runtime, name)).start.side_effect = start

    def test_close_policy_does_not_close_source_until_destination_is_active(self):
        from dataclasses import replace
        from karyo_profiles.logind import Session
        self.setup()
        self.store.policies['home'] = replace(self.store.policies['home'], on_leave='close')
        owned = Mock(closed=False)
        owned.manager.account = HOME
        self.registry.profiles['source'] = owned
        self.sessions.rows['w2'] = Session('w2', 'work', 1001, 8, False)
        def close():
            self.assertTrue(self.sessions.rows['w2'].active)
        owned.close.side_effect = close
        self.assertTrue(self.switcher.switch(HOME, 'work')['changed'])
        owned.close.assert_called_once_with()
        self.assertIn(owned.token, self.registry.returned)

    def test_failed_destination_activation_keeps_source_applications(self):
        from dataclasses import replace
        from karyo_profiles.logind import Session
        self.setup()
        self.store.policies['home'] = replace(self.store.policies['home'], on_leave='close')
        owned = Mock(closed=False)
        owned.manager.account = HOME
        self.registry.profiles['source'] = owned
        self.sessions.rows['w2'] = Session('w2', 'work', 1001, 8, False)
        self.sessions.activation_error = SessionError('unavailable')
        with self.assertRaises(SessionError):
            self.switcher.switch(HOME, 'work')
        owned.close.assert_not_called()
        self.assertFalse(self.registry.returned)

    def test_public_switch_allocates_in_order_and_registers_before_enter(self):
        self.setup()
        def enter(caller, **options):
            self.assertTrue(self.store.held)
            self.assertIs(self.registry.profiles["owned"], self.scope)
            self.assertEqual(caller, HOME)
            self.assertIs(options["reauthorize"], authorize)
            return {"user": "work", "starting": True}
        authorize = Mock(return_value=HOME)
        self.scope.enter.side_effect = enter
        self.assertEqual(self.switcher.switch(HOME, "work", reauthorize=authorize),
                         {"user": "work", "starting": True})
        self.assertEqual(self.events, ["JournalNetwork", "JournalForwarding", "JournalDNS",
                                      "JournalNetworkService","HostNetworkPolicy","JournalSession"])
        self.network_service.release_handles.assert_called_once_with()
        self.policy.release_handles.assert_called_once_with()
        self.assertFalse(self.store.held)

    def test_protected_target_cannot_use_an_ordinary_or_existing_login(self):
        from karyo_profiles.model import DesktopSettings
        from karyo_profiles.logind import Session
        from karyo_profiles.vpn_chain import ChainPolicy
        self.setup()
        chain = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-group')
        self.store.policies["work"] = DesktopSettings(vpn="chain", vpn_chain=chain)
        with self.assertRaises(runtime.ProviderUnavailable):
            self.switcher.start(HOME, "work")
        self.sessions.rows["w2"] = Session("w2", "work", 1001, 8, False)
        with self.assertRaises(runtime.ProviderUnavailable):
            self.switcher.switch(HOME, "work")
        self.assertFalse(any(call[0] == "activate" for call in self.sessions.calls))
        self.assertEqual(self.events, [])

    def test_recheck_after_locks_and_caller_validation_precedes_activation(self):
        from karyo_profiles.logind import Session
        from karyo_profiles.model import DesktopSettings
        from karyo_profiles.vpn_chain import ChainPolicy
        self.setup()
        chain = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-group')
        self.store.policies['work'] = DesktopSettings(vpn='chain', vpn_chain=chain, password='home')
        self.sessions.rows['w2'] = Session('w2', 'work', 1001, 8, False)
        authorize = Mock(return_value=HOME)

        def lost():
            self.assertTrue(self.store.held)
            self.assertTrue(self.sessions.rows['w2'].locked)
            self.assertEqual(authorize.call_count, 2)
            raise runtime.ProviderUnavailable()

        with patch.object(self.switcher, '_destination_guard', return_value=lost):
            with self.assertRaises(runtime.ProviderUnavailable):
                self.switcher.switch(HOME, 'work', reauthorize=authorize)
        self.assertFalse(any(call[0] == 'activate' for call in self.sessions.calls))
        self.assertEqual(self.events, [])

    def test_retained_gateway_is_not_an_ordinary_target_after_settings_removal(self):
        from karyo_profiles.logind import Session
        self.setup()
        self.sessions.rows['w2'] = Session('w2', 'work', 1001, 8, False)
        self.registry.journal.snapshot.return_value = {
            'profiles': [{'account': {'uid': WORK.uid}, 'vpn_chain': {}}]}
        with self.assertRaises(runtime.ProviderUnavailable):
            self.switcher.switch(HOME, 'work')
        self.assertFalse(any(call[0] == 'activate' for call in self.sessions.calls))

    def test_running_session_does_not_allocate_or_require_networking_policy(self):
        self.setup()
        from karyo_profiles.logind import Session
        self.sessions.rows["w2"] = Session("w2", "work", 1001, 8, False)
        self.assertTrue(self.switcher.switch(HOME, "work")["changed"])
        self.assertEqual(self.events, [])
        runtime.enabled.assert_not_called()

    def test_disabled_or_unready_runtime_never_allocates(self):
        for phase in ("enabled", "forwarding_ready"):
            with self.subTest(phase=phase):
                self.setup()
                if phase == "enabled":
                    runtime.enabled.return_value = False
                    error = DesktopStopped
                else:
                    getattr(runtime, phase).side_effect = RuntimeError("unavailable")
                    error = RuntimeError
                with self.assertRaises(error):
                    self.switcher.start(HOME, "work")
                self.assertEqual(self.events, [])
                self.patches.close()

    def test_unavailable_dns_starts_the_private_graph_under_a_cold_barrier(self):
        self.setup()
        runtime.discover_dns.side_effect = RuntimeError("No upstream")
        self.assertTrue(self.switcher.start(HOME, "work")["starting"])
        self.assertEqual(self.events, ["JournalNetwork", "ColdNetwork", "JournalDNS",
                                      "JournalNetworkService", "HostNetworkPolicy", "JournalSession"])
        runtime.JournalForwarding.start.assert_not_called()
        self.assertIsNone(runtime.JournalDNS.start.call_args.args[2].physical)

    def test_foreign_main_locked_expired_or_missing_source_never_starts(self):
        for case in ("foreign", "main", "locked", "expired", "source"):
            with self.subTest(case=case):
                self.setup()
                target = "work"
                if case == "foreign": target = "elsewhere"
                if case == "main": target = "home"
                if case == "locked": self.accounts.hash = "!fixture"
                if case == "expired": self.accounts.expiry = 1
                if case == "source": self.sessions.rows.clear()
                with self.assertRaises((PermissionError, DesktopStopped)):
                    self.switcher.start(HOME, target)
                self.assertEqual(self.events, [])
                self.patches.close()




    def test_lost_authorization_before_allocation_never_starts(self):
        self.setup()
        authorize = Mock(side_effect=[HOME, WORK])
        with self.assertRaises(PermissionError):
            self.switcher.start(HOME, "work", reauthorize=authorize)
        self.assertEqual(self.events, [])

    def test_retained_profile_receipt_blocks_duplicate_start(self):
        self.setup()
        self.registry.journal.snapshot.return_value = {"profiles": [{"account": {"uid": 1001}}]}
        with self.assertRaises(JournalRetained):
            self.switcher.start(HOME, "work")
        self.assertEqual(self.events, [])

    def test_enter_failure_keeps_fully_owned_session_registered(self):
        self.setup()
        self.scope.enter.side_effect = PermissionError("caller ended")
        with self.assertRaises(PermissionError):
            self.switcher.start(HOME, "work")
        self.assertIs(self.registry.profiles["owned"], self.scope)
        self.scope.release_handles.assert_not_called()
        self.dns.release_handles.assert_not_called()

    def test_partial_start_closes_observers_without_erasing_receipts(self):
        self.setup()
        runtime.JournalSession.start.side_effect = RuntimeError("session failed")
        with patch.object(runtime.os, "close") as close, self.assertRaises(RuntimeError):
            self.switcher.start(HOME, "work")
        self.dns.release_handles.assert_called_once_with()
        close.assert_called_once_with(23)
        self.assertIsNone(self.network.network.fd)
        self.registry.journal.change.assert_not_called()
        self.network.close.assert_not_called()
        self.assertEqual(self.registry.profiles, {})

    def test_cannot_mix_registry_and_configuration_locks(self):
        with self.assertRaises(ValueError):
            runtime.RuntimeSwitcher(object(), registry=Mock(store=object()))
