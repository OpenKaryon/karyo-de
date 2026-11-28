# SPDX-License-Identifier: GPL-3.0-or-later
"""A late physical seed must survive NM's subsequent VPN DNS publication."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_dns import SEED, SPEC
from karyo_profiles.dns import DNSSeed
from karyo_profiles.network_uplink import refresh_uplink_dns, uplink_uuid
from karyo_profiles.services import ServiceError


class NativeConnectionModel:
    def __init__(self):
        self.saved = ((), ())
        self.applied = ((), ())
        self.calls = []
        self.fail_reapply = False
        self.identity = None

    def run(self, *argv):
        self.calls.append(argv)
        a = argv[7:]
        if a == ('--terse', '--fields', 'UUID,DEVICE', 'connection', 'show', '--active'):
            return self.identity + ':eth0\n'
        if a[:1] == ('--get-values',):
            name = a[1]
            if a[2:4] == ('connection', 'show'):
                return ','.join(self.saved[0 if name == 'ipv4.dns' else 1]) + '\n'
            if name == 'IP4.DOMAIN':
                return 'membership.invalid\n'
            if name not in ('IP4.DNS', 'IP4.SEARCHES'):
                raise AssertionError(name)
            return '\n'.join(self.applied[0 if name == 'IP4.DNS' else 1]) + '\n'
        if a[:3] == ('connection', 'modify', '--temporary'):
            assert a[3:5] == ('uuid', self.identity)
            self.saved = tuple(tuple(x for x in a[i].split(',') if x) for i in (6, 8))
            return ''
        if a == ('device', 'reapply', 'eth0'):
            if self.fail_reapply:
                self.fail_reapply = False
                raise ServiceError('Native reapply temporarily unavailable')
            self.applied = self.saved
            return ''
        raise AssertionError(a)


class UplinkDNSTest(unittest.TestCase):
    def setUp(self):
        self.native = NativeConnectionModel()
        self.scope = SimpleNamespace(verify=Mock(),
            files=SimpleNamespace(plan=SimpleNamespace(seed=SEED, bus_address='unix:path=/run/owned/bus')),
            network=SimpleNamespace(spec=SPEC, command=self.native))
        self.native.identity = uplink_uuid(self.scope)

    def refresh(self):
        with patch('karyo_profiles.network_uplink.uplink_flags', return_value=1):
            return refresh_uplink_dns(self.scope)

    def test_cold_empty_profile_receives_dns_and_search_without_connection_down(self):
        self.assertTrue(self.refresh())
        self.assertEqual(self.native.saved, (SEED.servers, SEED.search))
        self.assertEqual(self.native.applied, self.native.saved)
        self.assertFalse(any('down' in a for a in self.native.calls))
        self.assertTrue(all(a[1] == 'DBUS_SYSTEM_BUS_ADDRESS=unix:path=/run/owned/bus' for a in self.native.calls))

    def test_unchanged_applied_seed_does_not_reapply_or_modify(self):
        self.native.saved = self.native.applied = SEED.servers, SEED.search
        self.assertFalse(self.refresh())
        self.assertFalse(any('modify' in a or 'reapply' in a for a in self.native.calls))

    def test_interruption_after_profile_update_retries_the_unapplied_dns(self):
        self.native.fail_reapply = True
        with self.assertRaisesRegex(ServiceError, 'temporarily'):
            self.refresh()
        self.assertEqual(self.native.saved, (SEED.servers, SEED.search))
        self.assertEqual(self.native.applied, ((), ()))
        self.assertTrue(self.refresh())
        self.assertEqual(self.native.applied, self.native.saved)

    def test_changed_physical_dns_and_removed_search_replace_old_applied_values(self):
        self.native.saved = self.native.applied = SEED.servers, SEED.search
        self.scope.files.plan.seed = replace(SEED, servers=('192.0.2.53',), search=())
        self.assertTrue(self.refresh())
        self.assertEqual(self.native.applied, (('192.0.2.53',), ()))

    def test_still_offline_does_not_touch_nm(self):
        self.scope.files.plan.seed = DNSSeed(None, ())
        self.assertFalse(self.refresh())
        self.assertEqual(self.native.calls, [])

    def test_unexpected_persistent_base_is_retained(self):
        with patch('karyo_profiles.network_uplink.uplink_flags', return_value=0):
            with self.assertRaisesRegex(ServiceError, 'temporary'):
                refresh_uplink_dns(self.scope)
        self.assertEqual(self.native.calls, [])


if __name__ == '__main__':
    unittest.main()
