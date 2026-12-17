# SPDX-License-Identifier: GPL-3.0-or-later
"""Normal enable, interrupted publication and exact configuration restoration."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles import main_activation as activation
from karyo_profiles.credentials import LocalAccount
from karyo_profiles.model import Ownership
from karyo_profiles.main_dispatcher import managed_users

ORIGINAL = 'auth required pam_unix.so\n@include common-account\nsession required pam_limits.so\n@include common-session\n@include common-password\n'


@unittest.skipUnless(os.geteuid() == 0, 'native root temporary configuration fixture')
class ActivationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir='/root')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.pam = self.root/'pam';self.pam.mkdir()
        for name in activation.NAMES:(self.pam/name).write_text(ORIGINAL)
        (self.pam/'common-session').write_text('session optional pam_systemd.so\n')
        self.policy = self.root/'policy/main_login.conf'
        self.module = self.root/'security/pam_karyo_network.so';self.module.parent.mkdir()
        self.module.write_bytes(b'\x7fELFfixture')
        self.command = Mock();self.command.run.return_value = 'inactive\n'
        self.account = LocalAccount('home', 16098, 16098, '/home/home', '/bin/bash')
        self.accounts = Mock();self.accounts.account.return_value = self.account
        self.store = SimpleNamespace(locked=nullcontext, ownership=lambda: Ownership.parse('home\n'))
        for name, options in (('offline', {}), ('enabled', {'return_value': True}), ('forwarding_ready', {})):
            patched = patch.object(activation, name, **options)
            patched.start();self.addCleanup(patched.stop)

    def run_operation(self, operation, **kwargs):
        return activation.activate(operation, ['home'] if operation == 'enable' else [], self.module,
            store=self.store, accounts=self.accounts, sessions=Mock(), command=self.command,
            pam=self.pam, state=self.root/'state', policy=self.policy, **kwargs)

    def test_short_lived_process_delays_boot_without_publishing_a_partial_policy(self):
        self.accounts.by_uid.return_value = self.account
        with patch.object(activation, 'Sessions') as sessions, patch.object(activation.time, 'sleep') as sleep:
            sessions.return_value.owners.return_value = []
            def paused(_):
                self.assertFalse(self.policy.exists())
                self.assertFalse((self.root/'state/state.json').exists())
                self.assertEqual((self.pam/'lightdm').read_text(), ORIGINAL)
            sleep.side_effect = paused
            activation.offline.side_effect = [activation.JournalRetained('busy'), None]
            result = activation.activate('enable', ['home'], self.module, include_families=True,
                store=self.store, accounts=self.accounts, command=self.command, pam=self.pam,
                state=self.root/'state', policy=self.policy)
            self.assertEqual(result['main_login'], 'active')
            sleep.assert_called_once()
            self.assertEqual(activation.offline.call_count, 2)

    def test_busy_activation_stays_bounded_and_never_ignores_ownership(self):
        self.accounts.by_uid.return_value = self.account
        activation.offline.side_effect = activation.JournalRetained('busy')
        with patch.object(activation.time, 'sleep') as sleep:
            sessions = Mock()
            sessions.owners.return_value = []
            def attempt():
                activation.activate('enable', ['home'], self.module, include_families=True,
                    store=self.store, accounts=self.accounts, sessions=sessions, command=self.command,
                    pam=self.pam, state=self.root/'state', policy=self.policy)
            with self.assertRaises(activation.JournalRetained):attempt()
            self.assertEqual(sleep.call_count, 6)
            sleep.reset_mock()
            sessions.owners.return_value = [object()]
            with self.assertRaises(activation.JournalRetained):attempt()
            sessions.owners.return_value = []
            self.accounts.by_uid.return_value = object()
            with self.assertRaises(activation.JournalRetained):attempt()
            sleep.assert_not_called()
            self.assertFalse(self.policy.exists())
            self.assertEqual((self.pam/'lightdm').read_text(), ORIGINAL)

    def test_login_starting_while_busy_preserves_the_original_stack(self):
        self.accounts.by_uid.return_value = self.account
        activation.offline.side_effect = [activation.JournalRetained('busy'), None]
        self.command.run.side_effect = ['inactive', 'activating']
        with patch.object(activation.time, 'sleep'):
            sessions = Mock()
            sessions.owners.return_value = []
            with self.assertRaisesRegex(RuntimeError, 'Stop LightDM'):
                activation.activate('enable', ['home'], self.module, include_families=True,
                    store=self.store, accounts=self.accounts, sessions=sessions, command=self.command,
                    pam=self.pam, state=self.root/'state', policy=self.policy)
        self.assertFalse(self.policy.exists())
        self.assertEqual((self.pam/'lightdm').read_text(), ORIGINAL)

    def test_enable_and_disable_preserve_auth_account_password_and_common_session(self):
        self.assertEqual(self.run_operation('enable')['main_login'], 'active')
        for name in activation.NAMES:
            result = (self.pam/name).read_text()
            self.assertEqual(result, activation.patched(ORIGINAL, self.module))
            self.assertIn('prepare desktop=karyo\n@include common-session\nsession requisite', result)
        self.assertEqual(json.loads(self.policy.read_text()), {'version': 1, 'users': ['home']})
        self.assertEqual(self.policy.stat().st_mode & 0o777, 0o600)
        self.run_operation('disable')
        self.assertFalse(self.policy.exists())
        for name in activation.NAMES:self.assertEqual((self.pam/name).read_text(), ORIGINAL)
        self.assertEqual((self.pam/'common-session').read_text(), 'session optional pam_systemd.so\n')

    def test_repeated_boot_only_refreshes_receipt_after_comment_change(self):
        self.run_operation('enable')
        with patch.object(activation, 'atomic_write', wraps=activation.atomic_write) as write:
            self.run_operation('enable')
            write.assert_not_called()
            common = self.pam/'common-session'
            common.write_text('# Package update\n\n  session optional pam_systemd.so  \n')
            self.run_operation('enable')
            self.assertEqual([call.args[1] for call in write.call_args_list], ['state.json'])
            self.run_operation('enable')
            self.assertEqual(write.call_count, 1)
        self.run_operation('disable')
        self.run_operation('enable')

    def test_rule_changes_require_explicit_review_of_current_bytes(self):
        common = self.pam/'common-session'
        common.write_text('session required pam_limits.so\nsession optional pam_systemd.so\n')
        self.run_operation('enable')
        receipt = self.root/'state/state.json'
        before = receipt.read_bytes()
        common.write_text('session optional pam_systemd.so\nsession required pam_limits.so\n')
        with self.assertRaisesRegex(ValueError, 'review'):
            self.run_operation('enable')
        self.assertEqual(receipt.read_bytes(), before)
        self.run_operation('disable')
        with self.assertRaises(ValueError):
            self.run_operation('enable', reviewed='0'*64)
        digest = activation.hashlib.sha256(common.read_bytes()).hexdigest()
        self.run_operation('enable', reviewed=digest)
        self.run_operation('enable')
        common.write_text('# session optional pam_systemd.so\nsession optional pam_other.so pam_systemd.so\n')
        with self.assertRaises(ValueError):
            self.run_operation('enable', reviewed=activation.hashlib.sha256(common.read_bytes()).hexdigest())

    def test_legacy_digest_is_upgraded_only_from_known_bytes(self):
        self.run_operation('enable')
        receipt = self.root/'state/state.json'
        value = json.loads(receipt.read_text())
        del value['rules_sha256']
        receipt.write_text(json.dumps(value))
        self.run_operation('enable')
        self.assertIn('rules_sha256', json.loads(receipt.read_text()))

    def test_registered_main_accounts_follow_the_locked_family_registry(self):
        def selected():
            return managed_users(self.policy, store=self.store)
        self.store.ownership = lambda: Ownership.parse('home desk1\nother desk2\n')
        self.run_operation('enable')
        self.assertEqual(selected(), ('home',))
        self.run_operation('enable', include_families=True)
        self.assertEqual(selected(), ('home', 'other'))
        self.store.ownership = lambda: Ownership.parse('home desk1\nother desk2\nthird\n')
        self.assertEqual(selected(), ('home', 'other', 'third'))
        self.run_operation('enable', include_families=True)
        self.store.ownership = lambda: Ownership.parse('home desk1\nthird\n')
        self.assertEqual(selected(), ('home', 'third'))
        self.run_operation('disable')
        self.assertEqual(selected(), ())

    def test_family_upgrade_recovers_when_policy_publication_is_interrupted(self):
        self.run_operation('enable')
        write = activation.atomic_write
        def interrupted(directory, name, data, **options):
            if name == 'main_login.conf':raise RuntimeError('interrupted')
            write(directory, name, data, **options)
        with patch.object(activation, 'atomic_write', side_effect=interrupted):
            with self.assertRaises(RuntimeError):self.run_operation('enable', include_families=True)
        self.run_operation('enable', include_families=True)
        self.assertTrue(json.loads(self.policy.read_text())['include_families'])

    def test_interrupted_install_replays_only_recorded_targets(self):
        original_write = activation.atomic_write
        def interrupted(directory, name, data, **options):
            original_write(directory, name, data, **options)
            if name == 'lightdm':raise RuntimeError('Interrupted after the first PAM replacement')
        with patch.object(activation, 'atomic_write', side_effect=interrupted):
            with self.assertRaises(RuntimeError):self.run_operation('enable')
        self.assertFalse(self.policy.exists())
        self.assertEqual((self.pam/'lightdm-autologin').read_text(), ORIGINAL)
        self.assertEqual(self.run_operation('enable')['main_login'], 'active')
        self.run_operation('disable')
        self.assertEqual((self.pam/'lightdm').read_text(), ORIGINAL)

    def test_later_common_session_update_does_not_prevent_own_integration_removal(self):
        self.run_operation('enable')
        (self.pam/'common-session').write_text('session optional pam_systemd.so\nsession optional pam_umask.so\n')
        self.run_operation('disable')
        self.assertIn('pam_umask.so', (self.pam/'common-session').read_text())
        self.assertEqual((self.pam/'lightdm').read_text(), ORIGINAL)

    def test_running_display_manager_requires_explicit_maintenance_before_writes(self):
        self.command.run.return_value = 'active\n'
        with self.assertRaisesRegex(RuntimeError, 'Stop LightDM'):self.run_operation('enable')
        self.assertFalse((self.root/'state').exists())
        self.assertEqual((self.pam/'lightdm').read_text(), ORIGINAL)

    def test_disabled_integration_can_select_a_different_main_account(self):
        self.run_operation('enable')
        self.run_operation('disable')
        other = LocalAccount('other', 16097, 16097, '/home/other', '/bin/bash')
        self.accounts.account.return_value = other
        result = activation.activate('enable', ['other'], self.module, store=self.store,
            accounts=self.accounts, sessions=Mock(), command=self.command, pam=self.pam,
            state=self.root/'state', policy=self.policy)
        self.assertEqual(result['users'], ['other'])
        self.assertEqual(json.loads(self.policy.read_text())['users'], ['other'])
        self.run_operation('disable')
        self.assertEqual((self.pam/'lightdm').read_text(), ORIGINAL)


if __name__ == '__main__':unittest.main()
