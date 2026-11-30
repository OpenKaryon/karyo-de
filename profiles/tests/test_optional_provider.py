# SPDX-License-Identifier: GPL-3.0-or-later
"""Ordinary migration behavior for retired optional service ownership."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.journal import JournalRetained
from karyo_profiles.model import DesktopSettings
from karyo_profiles.optional_provider import recover_providers, restore_optional


class OptionalProviderMigrationTest(unittest.TestCase):
    def test_ordinary_desktop_needs_no_extension(self):
        journal = Mock()
        journal.record.return_value = {'token': 'owned'}
        journal.snapshot.return_value = {'profiles': [{'token': 'owned'}]}
        self.assertIsNone(restore_optional(journal, SimpleNamespace(token='owned')))
        store = Mock()
        recover_providers(journal, store)
        store.assert_not_called()

    def test_retained_extension_is_not_adopted_or_swept(self):
        journal = Mock()
        value = {'token': 'owned', 'provider': {'kind': 'administrator-extension'}}
        journal.record.return_value = value
        journal.snapshot.return_value = {'profiles': [value]}
        store = Mock()
        with self.assertRaises(JournalRetained):
            restore_optional(journal, SimpleNamespace(token='owned'))
        with self.assertRaises(JournalRetained):
            recover_providers(journal, store)
        self.assertEqual(journal.snapshot.return_value['profiles'], [value])
        store.assert_not_called()

    def test_unknown_daemon_selection_requires_explicit_migration(self):
        with self.assertRaises(ValueError):
            DesktopSettings.parse('VPN=administrator-extension\n')
        self.assertEqual(DesktopSettings.parse('VPN=none\n'), DesktopSettings())
