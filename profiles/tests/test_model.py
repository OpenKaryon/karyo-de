# SPDX-License-Identifier: GPL-3.0-or-later
"""Policy regressions without invoking account, PAM, session or network commands."""
import ipaddress
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.model import (DesktopAddress, DesktopSettings, MAX_CONFIG_BYTES, Ownership,
                                  account_name, label, root_file)


class OwnershipTest(unittest.TestCase):
    def test_legacy_lines_preserve_order_and_independent_families(self):
        mapping = Ownership.parse("# main then children\n qaowner work labqa # comment\n other project\n")
        self.assertEqual(mapping.families, (("qaowner", "work", "labqa"), ("other", "project")))
        self.assertEqual(mapping.owner("labqa"), "qaowner")
        self.assertTrue(mapping.is_child("work"))
        self.assertFalse(mapping.is_child("qaowner"))
        self.assertEqual(mapping.family("project"), ("other", "project"))
        self.assertEqual(mapping.family("outside"), ("outside",))
        self.assertEqual(Ownership.parse(mapping.serialize()), mapping)

    def test_child_creation_from_a_child_adds_only_a_sibling(self):
        mapping = Ownership.parse("qaowner work\nother project\n")
        result = mapping.with_child("work", "labqa")
        self.assertEqual(result.family("labqa"), ("qaowner", "work", "labqa"))
        self.assertEqual(result.owner("labqa"), "qaowner")
        self.assertEqual(mapping.family("work"), ("qaowner", "work"))
        self.assertEqual(result.family("project"), ("other", "project"))

    def test_unconfigured_account_can_create_its_own_family(self):
        mapping = Ownership.parse("other project\n").with_child("qaowner", "work")
        self.assertEqual(mapping.family("qaowner"), ("qaowner", "work"))

    def test_ambiguous_nested_and_duplicate_ownership_is_rejected(self):
        for value in ("qaowner qaowner", "qaowner work\nother work", "qaowner work\nwork nested"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Ownership.parse(value)
        mapping = Ownership.parse("qaowner work\nother project")
        for caller, child in (("work", "work"), ("work", "qaowner"), ("work", "project"), ("outside", "outside")):
            with self.subTest(caller=caller, child=child), self.assertRaises(ValueError):
                mapping.with_child(caller, child)

    def test_unsafe_accounts_and_mutable_policy_are_rejected(self):
        for name in ("../user", "-option", "with space", "root\n", "a/b", "a:b", "a" * 33, "", "тест"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                account_name(name)
        self.assertEqual(account_name("a" * 32), "a" * 32)
        self.assertEqual(account_name("machine$"), "machine$")
        for rows in ([["qaowner", "work"]], (["qaowner", "work"],), ((),)):
            with self.assertRaises(ValueError):
                Ownership(rows)

    def test_bounded_utf8_and_nul_policy(self):
        for value in ("\0", "#" * (MAX_CONFIG_BYTES + 1), "#" + "я" * MAX_CONFIG_BYTES):
            with self.assertRaises(ValueError):
                Ownership.parse(value)


class SettingsTest(unittest.TestCase):
    def test_existing_default_serialization_remains_stable(self):
        self.assertEqual(DesktopSettings().serialize(), "PASSWORD=none\nVPN=none\nWORKSTATION=no\n")

    def test_chain_fields_are_atomic_and_loss_defaults_to_block(self):
        from karyo_profiles.vpn_chain import ChainPolicy
        fields = ("VPN_OUTER=org.example.Outer\nVPN_INNER=org.example.Inner\n"
                  "VPN_EXIT_GROUP=qa-group\n")
        text = "VPN=chain\n" + fields
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-group')
        self.assertEqual(DesktopSettings.parse(text), DesktopSettings(vpn='chain', vpn_chain=policy))
        for mode in ('block', 'direct-inner-only'):
            settings = DesktopSettings.parse(text + 'VPN_OUTER_LOSS=' + mode + '\n')
            self.assertEqual(settings.vpn_chain.outer_loss, mode)
            self.assertEqual(DesktopSettings.parse(settings.serialize()), settings)
        for bad in (fields, 'VPN=none\n' + fields, 'VPN=chain\n', text + 'VPN_OUTER_LOSS=direct',
                    text + fields, text.replace('.Inner', '.Outer'), text.replace('qa-group', 'wrong group'),
                    text.replace('VPN_INNER=', '#VPN_INNER='), 'VPN_OUTER_LOSS=block'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                DesktopSettings.parse(bad)
        for bad in (dict(vpn_chain=policy), dict(vpn='chain'), dict(vpn='chain', vpn_chain={})):
            with self.assertRaises(ValueError):
                DesktopSettings(**bad)

    def test_encrypted_home_shares_separate_entry_password(self):
        for leave in ("keep", "close"):
            value = DesktopSettings(password="separate", home_encryption="fscrypt", on_leave=leave)
            self.assertEqual(DesktopSettings.parse(value.serialize()), value)
        for password in ("none", "home"):
            with self.assertRaises(ValueError):
                DesktopSettings(password=password, home_encryption="fscrypt")
        for bad in ("unmount", "", [], None):
            with self.assertRaises(ValueError):
                DesktopSettings(on_leave=bad)



    def test_labels_preserve_unicode_but_reject_record_and_display_controls(self):
        self.assertEqual(label("  Тестовая среда  "), "Тестовая среда")
        for value in ("", " \u00a0 ", "two\nlines", "x:y", "x,y", "\u202eSpoof", "x\u2028y", "a" * 81):
            with self.subTest(value=value), self.assertRaises(ValueError):
                label(value)


class AddressTest(unittest.TestCase):
    def test_distinct_subnets_and_exact_last_boundary(self):
        first = DesktopAddress.for_uid(1000)
        second = DesktopAddress.for_uid(1001)
        last = DesktopAddress.for_uid(17383)
        self.assertEqual(str(first.subnet), "10.231.0.0/30")
        self.assertEqual(str(first.host), "10.231.0.1")
        self.assertEqual(str(first.child), "10.231.0.2")
        self.assertEqual(first.interface, "kd1000")
        self.assertFalse(first.subnet.overlaps(second.subnet))
        self.assertEqual(str(last.child), "10.231.255.254")
        with self.assertRaises(ValueError):
            DesktopAddress.for_uid(17384)

    def test_invalid_uid_and_non_private_pools_are_rejected(self):
        for uid in (True, "1001", 999, 65534, -1):
            with self.subTest(uid=uid), self.assertRaises(ValueError):
                DesktopAddress.for_uid(uid)
        for pool in ("10.0.0.0/16", ipaddress.IPv4Network("127.0.0.0/8"),
                     ipaddress.IPv4Network("1.1.1.0/24"), ipaddress.IPv4Network("10.0.0.0/31"),
                     ipaddress.IPv6Network("fd00::/64")):
            with self.subTest(pool=pool), self.assertRaises(ValueError):
                DesktopAddress.for_uid(1000, pool)
        self.assertEqual(str(DesktopAddress.for_uid(1001, ipaddress.IPv4Network("192.168.8.0/24")).child),
                         "192.168.8.6")


class RootFileTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.current = self.root / "current.conf"
        self.legacy = self.root / "legacy.conf"

    def test_missing_maps_are_empty(self):
        self.assertEqual(Ownership.load(self.current, self.legacy), Ownership())

    def test_unsafe_types_permissions_and_ownership_are_refused(self):
        target = self.root / "target.conf"
        target.write_text("qaowner work\n")
        os.chmod(target, 0o666)
        with self.assertRaises(ValueError):
            root_file(target)
        os.chmod(target, 0o644)
        if os.getuid() != 0:
            with self.assertRaisesRegex(ValueError, "root-owned"):
                root_file(target)
        os.symlink(target, self.current)
        with self.assertRaises(OSError):
            Ownership.load(self.current, self.legacy)
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ValueError):
            root_file(fifo)

    @unittest.skipUnless(os.getuid() == 0, "native root-owned file fixtures")
    def test_current_file_precedes_legacy_and_invalid_current_never_falls_back(self):
        self.legacy.write_text("legacy child\n")
        self.current.write_text("qaowner work\n")
        os.chmod(self.legacy, 0o644)
        os.chmod(self.current, 0o644)
        self.assertEqual(Ownership.load(self.current, self.legacy).owner("work"), "qaowner")
        self.current.write_text("qaowner work\nother work\n")
        with self.assertRaises(ValueError):
            Ownership.load(self.current, self.legacy)
        self.current.write_text("")
        self.assertEqual(Ownership.load(self.current, self.legacy), Ownership())
        self.current.unlink()
        self.assertEqual(Ownership.load(self.current, self.legacy).owner("child"), "legacy")

    @unittest.skipUnless(os.getuid() == 0, "native root-owned file fixtures")
    def test_large_invalid_utf8_and_directory_are_not_ownership_files(self):
        self.current.write_bytes(b"x" * (MAX_CONFIG_BYTES + 1))
        with self.assertRaises(ValueError):
            root_file(self.current)
        self.current.write_bytes(b"\xff")
        with self.assertRaises(UnicodeError):
            root_file(self.current)
        with self.assertRaises(ValueError):
            root_file(self.root)


if __name__ == "__main__":
    unittest.main()
