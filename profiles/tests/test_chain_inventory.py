# SPDX-License-Identifier: GPL-3.0-or-later
"""Cold launch from private owner metadata in a fresh configuration root."""
from contextlib import ExitStack
from dataclasses import replace
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles import chain_inventory as inventory
from karyo_profiles.chain_start import ChainLaunch
from karyo_profiles.model import DesktopSettings, Ownership
from karyo_profiles.storage import ConfigStore
from karyo_profiles.switching import ProviderUnavailable
from karyo_profiles.underlay import PhysicalUnderlay
from karyo_profiles.vpn_chain import ChainPolicy
from karyo_profiles.vpn_chain_dns import ChainDNS
from karyo_profiles.vpn_chain_topology import ChainSubnets
from test_switching import WORK


@unittest.skipUnless(os.geteuid() == 0, 'Requires a root-owned configuration directory')
class InstalledLaunchTest(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory(dir='/root')
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.store = ConfigStore(self.root / 'config', self.root / 'legacy', self.root / 'run')
        self.registry = SimpleNamespace(store=self.store, chain_plans={})
        self.path = self.store.configuration / 'chain-launch.d/work.json'
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa')
        self.settings = DesktopSettings(vpn='chain', vpn_chain=policy, workstation=True)
        nets = ChainSubnets(*(IPv4Network(f'10.20.{n}.0/30') for n in range(1, 4)))
        dns = ChainDNS('workspace.test', IPv4Address('198.51.100.4'),
                       (('peer.workspace.test', IPv4Address('192.0.2.9')),))
        self.plan = ChainLaunch(WORK, policy, nets, dns,
                                (('tcp', IPv4Address('192.0.2.9'), 54321),),
                                inner_digest='a' * 64, outer_digest='b' * 64)
        self.inner = self.enterContext(patch.object(inventory, 'load_inner'))
        self.inner.return_value.workstation_only = True
        self.outer = self.enterContext(patch.object(inventory.OuterPackage, 'load'))
        self.discover = self.enterContext(patch.object(inventory, 'discover_underlay'))
        self.link = PhysicalUnderlay('eth0', 2, '192.0.2.2', 30, '192.0.2.1', 0)
        self.discover.return_value = self.link
        self.locks = self.enterContext(ExitStack())
        self.locks.enter_context(self.store.locked())
        self.store.save_ownership(Ownership.parse('home work\n'))
        self.store.save_settings(WORK.name, self.settings)
        inventory.install(self.store, self.plan)

    def launch(self, account=WORK):
        return inventory.select(self.registry, account, self.store.settings(account.name))

    direct = IPv4Network('10.20.4.0/30')

    def enable_choice(self):
        self.store.save_settings(WORK.name, replace(self.settings, next_outer_loss='block'))
        inventory.install(self.store, self.plan, direct_link=self.direct)

    def schedule(self, mode, confirm=lambda: WORK):
        # The operation owns its own store lock (as in the polkit helper).
        self.locks.close()
        try:
            return inventory.schedule(self.store, WORK, mode, confirm)
        finally:
            self.locks.enter_context(self.store.locked())

    def cold_start(self):
        settings = inventory.prepare_login(self.registry, WORK, self.store.settings(WORK.name))
        return inventory.select(self.registry, WORK, settings)

    def test_each_policy_takes_effect_only_on_cold_start(self):
        self.enable_choice()
        current = self.cold_start()
        self.assertIsNone(current.nets.direct)
        data = self.path.read_bytes()
        for mode, link in [('direct-inner-only', self.direct), ('block', None)]:
            previous = current.policy.outer_loss
            self.assertEqual(self.schedule(mode), {'user': 'work', 'current': previous, 'next': mode})
            self.assertEqual(self.store.settings('work').vpn_chain.outer_loss, previous)
            self.assertEqual(self.store.settings('work').next_outer_loss, mode)
            inventory.require_current(self.store, current)
            self.assertIs(self.registry.chain_plans[WORK.uid], current)
            old, current = current, self.cold_start()
            self.assertEqual(current.policy.outer_loss, mode)
            self.assertEqual(current.nets.direct, link)
            self.assertEqual(current.policy.exit_group, old.policy.exit_group)
            self.assertEqual(self.path.read_bytes(), data)
            self.assertEqual(current.inventory_digest, old.inventory_digest)
            with self.assertRaises(ProviderUnavailable):
                inventory.require_current(self.store, old)

    def test_fixed_inventory_cannot_be_upgraded_by_a_preference_alone(self):
        self.store.save_settings('work', replace(self.settings, next_outer_loss='direct-inner-only'))
        with self.assertRaises(ProviderUnavailable):
            self.cold_start()
        self.assertIsNone(self.registry.chain_plans.get(WORK.uid))
        self.assertEqual(self.store.settings('work').vpn_chain.outer_loss, 'block')

    def test_scheduling_cannot_select_another_workspace_or_account(self):
        self.enable_choice()
        self.locks.close()
        for account in (replace(WORK, name='home'), replace(WORK, uid=1005)):
            with self.assertRaises(ProviderUnavailable):
                inventory.schedule(self.store, account, 'direct-inner-only', lambda: account)
        self.assertEqual(self.store.settings('work').next_outer_loss, 'block')

    def test_choice_cancel_retains_original_mode_and_other_settings(self):
        self.enable_choice()
        self.schedule('direct-inner-only')
        self.store.save_settings('work', replace(self.store.settings('work'), on_leave='close'))
        self.schedule('block')
        self.assertIsNone(self.cold_start().nets.direct)
        self.assertEqual(self.store.settings('work').on_leave, 'close')

    def test_fixed_mode_changed_identity_or_missing_declaration_refused(self):
        with self.assertRaises(ProviderUnavailable):
            self.schedule('direct-inner-only')
        self.enable_choice()
        with self.assertRaises(PermissionError):
            self.schedule('direct-inner-only', lambda: replace(WORK, uid=1005))
        with self.assertRaises(ValueError):
            self.schedule('direct')
        self.outer.side_effect = PermissionError()
        with self.assertRaises(ProviderUnavailable):
            self.schedule('direct-inner-only')
        self.assertEqual(self.store.settings('work').next_outer_loss, 'block')

    def test_revoked_authority_cannot_consume_a_pending_choice(self):
        self.enable_choice()
        self.schedule('direct-inner-only')
        self.path.write_bytes(self.path.read_bytes().replace(b'qa', b'replaced'))
        with self.assertRaises(ProviderUnavailable):
            self.cold_start()
        self.assertEqual(self.store.settings('work').vpn_chain.outer_loss, 'block')
        self.discover.assert_not_called()

    def test_missing_or_colliding_spare_network_is_refused(self):
        self.store.save_settings('work', replace(self.settings, next_outer_loss='block'))
        for link in (None, self.plan.nets.physical, IPv4Network('192.0.2.8/30')):
            with self.assertRaises(ValueError):
                inventory.install(self.store, self.plan, direct_link=link)
        with self.assertRaises(ProviderUnavailable):
            self.schedule('direct-inner-only')

    def test_registered_child_rediscovered_after_logout(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(b'eth0', self.path.read_bytes())
        self.assertNotIn(b'192.0.2.2', self.path.read_bytes())
        first = self.launch()
        self.assertEqual(replace(first, physical=None, inventory_digest=None), self.plan)
        self.inner.assert_called_with(self.plan.policy.inner, expected=self.plan.inner_digest)
        self.outer.assert_called_with(self.plan.policy.outer, self.plan.outer_digest)
        self.discover.return_value = replace(self.link, index=5)
        second = self.launch()
        self.assertIsNot(first, second)
        self.assertEqual(second.physical.index, 5)
        self.assertEqual(first.inventory_digest, second.inventory_digest)

    def test_loss_policy_needs_a_matching_generated_inventory(self):
        self.launch()
        policy = replace(self.plan.policy, outer_loss='direct-inner-only')
        self.store.save_settings(WORK.name, replace(self.settings, vpn_chain=policy))
        with self.assertRaises(ProviderUnavailable):
            self.launch()
        self.assertFalse(self.registry.chain_plans)
        updated = replace(self.plan, policy=policy,
                          nets=replace(self.plan.nets, direct=IPv4Network('10.20.4.0/30')))
        inventory.install(self.store, updated)
        self.assertEqual(self.launch().nets.direct, updated.nets.direct)

    def test_replaced_account_or_family_cannot_reuse_registration(self):
        first = self.launch()
        for change in (dict(uid=1004), dict(gid=1005), dict(home='/home/other'), dict(shell='/bin/sh')):
            with self.subTest(change=change), self.assertRaises(ProviderUnavailable):
                self.launch(replace(WORK, **change))
        self.store.save_ownership(Ownership.parse('other work\n'))
        with self.assertRaises(ProviderUnavailable):
            self.launch()
        with self.assertRaises(ProviderUnavailable):
            inventory.require_current(self.store, first)

    def test_replaced_authorization_does_not_prolong_an_active_launch(self):
        first = self.launch()
        inventory.install(self.store, replace(self.plan, endpoints=(('tcp', IPv4Address('192.0.2.8'), 443),)))
        with self.assertRaises(ProviderUnavailable):
            inventory.require_current(self.store, first)
        self.assertNotEqual(first.inventory_digest, self.launch().inventory_digest)

    def test_missing_current_plan_cannot_use_legacy_or_cached_copy(self):
        first = self.launch()
        legacy = self.store.legacy / 'chain-launch.d'
        legacy.mkdir(parents=True)
        self.path.rename(legacy / self.path.name)
        with self.assertRaises(ProviderUnavailable):
            inventory.require_current(self.store, first)
        with self.assertRaises(ProviderUnavailable):
            self.launch()
        self.assertFalse(self.registry.chain_plans)

    def test_revoked_workspace_role_invalidates_the_live_plan(self):
        plan = self.launch()
        self.store.save_settings(WORK.name, replace(self.settings, workstation=False))
        with self.assertRaises(ProviderUnavailable):
            inventory.require_current(self.store, plan)

    def test_declaration_change_rejected_before_underlay(self):
        for validator in self.inner, self.outer:
            validator.side_effect = PermissionError()
            with self.assertRaises(ProviderUnavailable):
                self.launch()
            validator.side_effect = None
        self.store.save_settings(WORK.name, replace(self.settings, workstation=False))
        with self.assertRaises(ProviderUnavailable):
            self.launch()
        self.discover.assert_not_called()

    def test_readable_or_aliased_records_rejected(self):
        self.path.chmod(0o644)
        with self.assertRaises(ProviderUnavailable):
            self.launch()
        self.path.chmod(0o600)
        other = self.path.with_suffix('.other')
        os.link(self.path, other)
        with self.assertRaises(ProviderUnavailable):
            self.launch()
        self.path.unlink()
        self.path.symlink_to(other)
        with self.assertRaises(ProviderUnavailable):
            self.launch()
        self.discover.assert_not_called()

    def test_ambiguous_or_malformed_launch_rows_never_select_a_service(self):
        data = self.path.read_bytes()
        for invalid in [b'', b'[]', b'{"schema":1,' + data[1:], b'{"argv":[],' + data[1:],
                        data.replace(b'"schema":1', b'"schema":true'), b'[' * 5000,
                        data.replace(b'54321', b'true'), data.replace(b'54321', b'0'),
                        data.replace(b'10.20.1.0/30', b'10.20.2.0/30'), b' ' * 70000,
                        json.dumps(dict(json.loads(data), dns=None)).encode()]:
            with self.subTest(length=len(invalid)), self.assertRaises(ProviderUnavailable):
                self.path.write_bytes(invalid)
                self.launch()
        self.inner.assert_called_once()
        self.outer.assert_called_once()
        self.discover.assert_not_called()
