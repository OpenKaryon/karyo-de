# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.workspace_cycle import target


class CycleTest(unittest.TestCase):
    def test_workspace_cycle_stays_in_the_returned_family_and_wraps(self):
        rows = [{'user':'main','current':False}, {'user':'work','current':True}, {'user':'research','current':False}]
        self.assertEqual(target(rows,'next'),'research')
        self.assertEqual(target(rows,'previous'),'main')
        rows[1]['current']=False;rows[2]['current']=True
        self.assertEqual(target(rows,'next'),'main')
        self.assertIsNone(target([{'user':'main','current':True}],'next'))


if __name__ == '__main__':unittest.main()
