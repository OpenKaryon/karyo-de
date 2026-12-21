# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared literal contract vectors consumed independently by Python and Qt."""
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.model import Ownership, DesktopSettings

class PolicyCorpusTest(unittest.TestCase):
    def test_both_models_match_explicit_cross_language_contract(self):
        corpus = json.loads(Path(__file__).with_name("policy-corpus.json").read_text())
        for case in corpus["ownership"]:
            with self.subTest(ownership=case["text"]):
                if not case["valid"]:
                    with self.assertRaises(ValueError): Ownership.parse(case["text"])
                else:
                    value = Ownership.parse(case["text"])
                    for login, owner in case["owners"].items(): self.assertEqual(value.owner(login), owner)
        for case in corpus["settings"]:
            with self.subTest(settings=case["text"]):
                if not case["valid"]:
                    with self.assertRaises(ValueError): DesktopSettings.parse(case["text"])
                else:
                    value = DesktopSettings.parse(case["text"])
                    self.assertEqual((value.password,value.vpn,value.workstation),
                                     (case["password"],case["vpn"],case["workstation"]))
                    self.assertEqual(value.home_encryption, case.get("home_encryption", "none"))
                    self.assertEqual(value.on_leave, case.get("on_leave", "keep"))
                    self.assertEqual(value.application_role, case.get("application_role", ""))
                    self.assertEqual(value.vpn_chain and value.vpn_chain.exit_group, case.get("exit_group"))
                    self.assertEqual(value.next_outer_loss, case.get("next_outer_loss", ""))
                    self.assertEqual(DesktopSettings.parse(value.serialize()), value)
                    self.assertEqual(value.vpn_chain and value.vpn_chain.outer_loss, case.get("outer_loss"))

if __name__ == "__main__": unittest.main()
