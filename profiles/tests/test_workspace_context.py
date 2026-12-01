# SPDX-License-Identifier: GPL-3.0-or-later
import os
from pathlib import Path
import tempfile
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.context import current
from karyo_profiles.management import WorkspaceNames
from karyo_profiles.model import Ownership
from karyo_profiles.storage import ConfigStore
from karyo_profiles.workspace_cycle import target
from test_provision import FixtureAccounts


class CycleTest(unittest.TestCase):
    def test_workspace_cycle_stays_in_the_returned_family_and_wraps(self):
        rows = [{'user':'main','current':False}, {'user':'work','current':True}, {'user':'research','current':False}]
        self.assertEqual(target(rows,'next'),'research')
        self.assertEqual(target(rows,'previous'),'main')
        rows[1]['current']=False;rows[2]['current']=True
        self.assertEqual(target(rows,'next'),'main')
        self.assertIsNone(target([{'user':'main','current':True}],'next'))


@unittest.skipUnless(os.geteuid() == 0, 'root-owned presentation metadata')
class ContextTest(unittest.TestCase):
    def test_owner_label_and_real_home_remain_separate(self):
        with tempfile.TemporaryDirectory(dir='/root') as temporary:
            root=Path(temporary);store=ConfigStore(root/'etc',root/'legacy',root/'run')
            with store.locked():store.save_ownership(Ownership.parse('main work\nother\n'))
            accounts=FixtureAccounts()
            accounts.caption=lambda name:name
            value=current(store=store,accounts=accounts,uid=1001)
            self.assertEqual(value,{'owner':'main','workspace':'work','label':'work','home':'/home/work'})
            WorkspaceNames(store,accounts).rename(1000,'work','Research & development')
            renamed=current(store=store,accounts=accounts,uid=1001)
            self.assertEqual(renamed['label'],'Research & development')
            self.assertEqual(renamed['owner'],'main')
            self.assertEqual(renamed['home'],'/home/work')
            self.assertEqual(current(store=store,accounts=accounts,uid=2000)['owner'],'other')
            self.assertEqual(current(store=store,accounts=accounts,uid=2000)['label'],'Home')


if __name__ == '__main__':unittest.main()
