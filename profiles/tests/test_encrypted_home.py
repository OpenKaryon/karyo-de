# SPDX-License-Identifier: GPL-3.0-or-later
"""Kernel ABI and busy-file retirement checks; no mock cryptography."""
import errno
from pathlib import Path
import struct
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.encrypted_home import (ABSENT, PRESENT, INCOMPLETE,
    HomeEncryptionError, HomeBusy, EncryptedHomes, policy, key_status)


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

if __name__ == '__main__':
    unittest.main()
