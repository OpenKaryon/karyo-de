# SPDX-License-Identifier: GPL-3.0-or-later
"""Ordinary workspace naming and independent-account provisioning lifecycle."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.management import WorkspaceNames, UserProvisioner
from karyo_profiles.model import Ownership
from karyo_profiles.provision import CreationError
from karyo_profiles.storage import ConfigStore
from test_provision import FixtureBackend


class IndependentBackend(FixtureBackend):
    def activate_user(self, pending, password):
        assert self.store.ownership().family(pending.account.name) == (pending.account.name,)
        assert not self.store.ownership().is_child(pending.account.name)
        assert self.store.workspace_name(pending.account.name, '') == 'Home'
        assert self.store.settings(pending.account.name).password == 'none' and password
        if self.activation_failure:
            raise OSError('ordinary provisioning interruption')
        self.expired.discard(pending.account.name)


@unittest.skipUnless(os.geteuid() == 0, 'root-owned account metadata')
class ManagementTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir='/root')
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.store = ConfigStore(root/'etc', root/'legacy', root/'run')
        with self.store.locked():
            self.store.save_ownership(Ownership.parse('main work\nother\n'))
        self.backend = IndependentBackend(self.store)

    def test_leave_policy_changes_only_an_owned_workspace(self):
        names = WorkspaceNames(self.store, self.backend.accounts)
        result = names.options(1000, 'work', 'close')
        self.assertEqual(result, {'user': 'work', 'on_leave': 'close'})
        self.assertEqual(self.store.settings('work').on_leave, 'close')
        self.assertEqual(names.options(1000, 'work', 'keep')['on_leave'], 'keep')
        with self.assertRaises(PermissionError):
            names.options(1000, 'other', 'close')
        with self.assertRaises(ValueError):
            names.options(1000, 'main', 'close')

    def test_workspace_rename_preserves_account_and_family(self):
        before = self.store.ownership()
        account = self.backend.accounts.account('work')
        result = WorkspaceNames(self.store, self.backend.accounts).rename(1000, 'work', 'Research')
        self.assertEqual(result, {'user': 'work', 'label': 'Research'})
        self.assertEqual(self.store.workspace_name('work', 'Work'), 'Research')
        self.assertEqual(self.store.ownership(), before)
        self.assertEqual(self.backend.accounts.account('work'), account)
        self.assertEqual(self.store.workspace_name('main', 'Home'), 'Home')

    def test_independent_user_starts_its_own_family_and_home(self):
        user = UserProvisioner(self.store, self.backend).add(1000, 'Another person',
            name='person', password='ordinary-fixture-passphrase')
        self.assertEqual(self.store.ownership().family(user.name), ('person',))
        self.assertEqual(self.store.ownership().family('main'), ('main', 'work'))
        self.assertEqual(user.home, '/home/person')
        self.assertIn(('create', 'person', 'Another person', ()), self.backend.events)
        self.assertFalse(any(row[0] == 'groups-from' for row in self.backend.events))
        self.assertNotIn('ordinary-fixture-passphrase', ''.join(p.read_text() for p in self.store.configuration.rglob('*') if p.is_file()))

    def test_administrator_role_is_explicit(self):
        UserProvisioner(self.store, self.backend).add(1001, 'Developer', name='developer',
            password='ordinary-fixture-passphrase', administrator=True)
        self.assertIn(('create', 'developer', 'Developer', ('sudo',)), self.backend.events)

    def test_interrupted_creation_rolls_back_only_the_new_locked_user(self):
        self.backend.activation_failure = True
        with self.assertRaises(CreationError) as found:
            UserProvisioner(self.store, self.backend).add(1000, 'New person',
                name='newperson', password='ordinary-fixture-passphrase')
        self.assertFalse(found.exception.retained)
        self.assertNotIn('newperson', self.backend.accounts.users)
        self.assertNotIn('newperson', self.store.workspace_names())
        self.assertFalse(self.store.has_settings('newperson'))
        self.assertEqual(self.store.ownership(), Ownership.parse('main work\nother\n'))

    def test_failed_publication_preserves_preexisting_names(self):
        with self.store.locked():
            self.store.save_workspace_name('work', 'Existing label')
        with patch.object(self.store, 'save_ownership', side_effect=OSError('disk unavailable')):
            with self.assertRaises(CreationError):
                UserProvisioner(self.store, self.backend).add(1000, 'New person',
                    name='newperson', password='ordinary-fixture-passphrase')
        self.assertEqual(self.store.workspace_names(), {'work': 'Existing label'})


if __name__ == '__main__':
    unittest.main()
