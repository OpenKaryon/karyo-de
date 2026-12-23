# SPDX-License-Identifier: GPL-3.0-or-later
"""Kernel ABI and busy-file retirement checks; no mock cryptography."""
import errno
import io
import json
from pathlib import Path
import stat
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.encrypted_home import (ABSENT, PRESENT, INCOMPLETE,
    HomeEncryptionError, HomeBusy, HomePermissionsChanged, EncryptedHomes, policy, key_status)
from karyo_profiles.provision import AccountProvisioner, CreationError

MODULE = 'karyo_profiles.encrypted_home.'
ACCOUNT = SimpleNamespace(name='lab', uid=1002, gid=1002, home='/home/lab')


class KernelStateTest(unittest.TestCase):
    def test_v2_policy_and_exact_kernel_key_state(self):
        identifier = bytes(range(16))
        def ioctl(fd, request, value, mutate):
            if len(value) == 32:
                self.assertEqual(struct.unpack_from('=Q', value)[0], 24)
                value[8] = 2
                value[16:32] = identifier
            else:
                self.assertEqual(len(value), 128)
                self.assertEqual(value[8:24], identifier)
                struct.pack_into('=I', value, 64, INCOMPLETE)
        with patch('karyo_profiles.encrypted_home.fcntl.ioctl', side_effect=ioctl):
            self.assertEqual(policy(3), identifier.hex())
            self.assertEqual(key_status(3, identifier.hex()), INCOMPLETE)

    def test_missing_policy_is_not_an_encrypted_home(self):
        with patch('karyo_profiles.encrypted_home.fcntl.ioctl', side_effect=OSError(errno.ENODATA, 'none')):
            self.assertIsNone(policy(3))
        with patch('karyo_profiles.encrypted_home.fcntl.ioctl', side_effect=OSError(errno.EOPNOTSUPP, 'unsupported')):
            with self.assertRaises(HomeEncryptionError):
                policy(3)

    def test_partial_key_removal_is_never_reported_closed(self):
        homes = EncryptedHomes()
        with (patch.object(homes, 'expected', return_value=SimpleNamespace(policy='a'*32, device=1)),
              patch('karyo_profiles.encrypted_home.trusted_directory', return_value=3),
              patch('karyo_profiles.encrypted_home.os.fstat', return_value=SimpleNamespace(st_dev=1)),
              patch.object(homes, 'run', side_effect=HomeEncryptionError('busy')),
              patch('karyo_profiles.encrypted_home.policy', return_value='a' * 32),
              patch('karyo_profiles.encrypted_home.key_status', side_effect=[PRESENT, INCOMPLETE]),
              patch('karyo_profiles.encrypted_home.os.close')):
            with self.assertRaises(HomeBusy):
                homes.close(SimpleNamespace(home="/home/lab"))

    def test_kernel_absence_is_required_even_after_successful_tool_exit(self):
        homes = EncryptedHomes()
        with (patch.object(homes, 'expected', return_value=SimpleNamespace(policy='a'*32, device=1)),
              patch('karyo_profiles.encrypted_home.trusted_directory', return_value=3),
              patch('karyo_profiles.encrypted_home.os.fstat', return_value=SimpleNamespace(st_dev=1)),
              patch.object(homes, 'run'),
              patch('karyo_profiles.encrypted_home.policy', return_value='a' * 32),
              patch('karyo_profiles.encrypted_home.key_status', side_effect=[PRESENT, INCOMPLETE]),
              patch('karyo_profiles.encrypted_home.os.close')):
            with self.assertRaises(HomeBusy):
                homes.close(SimpleNamespace(home="/home/lab"))


class CloseRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.reset()
        self.receipt = dict(schema=1, name='lab', uid=1002, gid=1002, path='/home/lab',
                            device=1, inode=42, policy='a' * 32)
        self.homes = EncryptedHomes()
        self.stderr = io.StringIO()
        self.tool = self.start(patch.object(self.homes, 'run', side_effect=self.lock))
        self.start(patch.dict(MODULE + '_reported', clear=True))
        self.start(patch(MODULE + 'sys.stderr', self.stderr))
        self.start(patch(MODULE + 'trusted_directory', return_value=3))
        self.start(patch(MODULE + 'root_file', side_effect=lambda *a, **k: json.dumps(self.receipt)))
        self.start(patch(MODULE + 'policy', side_effect=lambda fd: self.policy))
        self.start(patch(MODULE + 'key_status', side_effect=lambda *a: self.key))
        self.chmods = [self.start(patch(MODULE + 'os.' + name)) for name in ('chmod', 'fchmod')]
        self.start(patch(MODULE + 'os.open', return_value=4))
        self.start(patch(MODULE + 'os.close'))
        self.start(patch(MODULE + 'os.fstat', side_effect=lambda fd: self.parent if fd == 3 else self.home))

    def start(self, item):
        value = item.start()
        self.addCleanup(item.stop)
        return value

    def reset(self):
        self.parent = SimpleNamespace(st_dev=1)
        self.home = SimpleNamespace(st_dev=1, st_ino=42, st_uid=1002, st_gid=1002)
        self.policy, self.key = 'a' * 32, PRESENT
        self.mode(0o700)

    def mode(self, value):
        self.home.st_mode = stat.S_IFDIR | value

    def lock(self, *arguments):
        self.key = ABSENT

    def test_changed_mode_is_pending_until_corrected_then_retry_locks(self):
        self.mode(0o750)
        for attempt in range(2):
            with self.assertRaisesRegex(HomePermissionsChanged, '0750 instead of 0700.*retry'):
                self.homes.close(ACCOUNT)
        self.tool.assert_not_called()
        self.assertEqual(self.stderr.getvalue().count('0750'), 1)
        self.assertNotIn(ACCOUNT.home, self.stderr.getvalue())
        self.mode(0o700)
        self.homes.close(ACCOUNT)
        self.tool.assert_called_once_with('lock', '/home/lab', '--all-users', '--quiet')
        for chmod in self.chmods:
            chmod.assert_not_called()

    def test_uncertain_identity_is_neither_retryable_nor_given_commands(self):
        def device():
            self.parent.st_dev = self.home.st_dev = 2
        cases = ((device, 'device number changed'),
                 (lambda: setattr(self.home, 'st_dev', 2), 'parent filesystem'),
                 (lambda: setattr(self.home, 'st_ino', 43), 'identity changed'),
                 (lambda: setattr(self.home, 'st_uid', 0), 'ownership changed'),
                 (lambda: setattr(self.home, 'st_gid', 0), 'ownership changed'),
                 (lambda: setattr(self, 'policy', 'b' * 32), 'identity changed'))
        for change, message in cases:
            for mode in (0o700, 0o750):
                with self.subTest(message=message, mode=mode):
                    self.reset()
                    change()
                    self.mode(mode)
                    with self.assertRaisesRegex(HomeEncryptionError, message) as caught:
                        self.homes.close(ACCOUNT)
                    self.assertNotIsInstance(caught.exception, HomeBusy)
        self.tool.assert_not_called()

    def test_mode_changed_during_lock_stays_pending_without_a_second_lock(self):
        def lock(*arguments):
            self.key = ABSENT
            self.mode(0o750)
        self.tool.side_effect = lock
        with self.assertRaises(HomePermissionsChanged):
            self.homes.close(ACCOUNT)
        self.mode(0o700)
        self.homes.close(ACCOUNT)
        self.tool.assert_called_once()

    def test_capture_still_requires_a_private_home(self):
        self.mode(0o750)
        with self.assertRaisesRegex(HomeEncryptionError, 'must be 0700'):
            self.homes.capture(ACCOUNT)


class ProvisionCloseTest(unittest.TestCase):
    def setUp(self):
        self.store, self.backend = MagicMock(), Mock()
        self.store.has_settings.return_value = False
        self.backend.accounts.account.return_value = ACCOUNT
        self.backend.accounts.expiry_day.return_value = 1
        self.backend.has_processes.return_value = False
        self.provision = AccountProvisioner(self.store, self.backend)
        root = patch('karyo_profiles.provision.os.geteuid', return_value=0)
        root.start()
        self.addCleanup(root.stop)

    def test_pending_close_is_diagnosed_and_retains_the_locked_account(self):
        self.backend.create.return_value = SimpleNamespace(account=ACCOUNT)
        self.backend.encrypt_home.side_effect = HomePermissionsChanged('Closure is pending')
        with (patch.object(EncryptedHomes, 'preflight'),
              patch.object(self.provision, 'choose_name', return_value='lab'),
              self.assertRaisesRegex(CreationError, 'Closure is pending') as caught):
            self.provision.add(1000, 'Lab', name='lab', protection='separate',
                               password='test-only-password', home_encryption='fscrypt')
        self.assertTrue(caught.exception.retained)
        self.backend.activate.assert_not_called()
        self.backend.remove_pending.assert_not_called()

    def test_explicit_retry_closes_only_an_unpublished_locked_account(self):
        with patch.object(EncryptedHomes, 'close', side_effect=[HomePermissionsChanged('pending'), None]) as close:
            with self.assertRaises(HomePermissionsChanged):
                self.provision.retry_home_close('lab')
            self.provision.retry_home_close('lab')
            self.assertEqual(close.call_count, 2)
            for target, safe, unsafe in ((self.store.has_settings, False, True),
                                         (self.store.workspace_names, {}, {'lab': 'Lab'}),
                                         (self.backend.accounts.expiry_day, 1, None),
                                         (self.backend.has_processes, False, True)):
                target.return_value = unsafe
                with self.assertRaises(ValueError):
                    self.provision.retry_home_close('lab')
                target.return_value = safe
            self.store.ownership.return_value.families = (('owner', 'lab'),)
            with self.assertRaises(ValueError):
                self.provision.retry_home_close('lab')
            self.assertEqual(close.call_count, 2)


if __name__ == '__main__':
    unittest.main()
