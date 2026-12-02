# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from network_fixture import ACCOUNT, files
from karyo_profiles.networks import NetworkSpec
from karyo_profiles.services import OwnedUnit, ServiceError
from karyo_profiles.tailscale_service import TailscaleScope


class StockTailscalePlan(unittest.TestCase):
    def scope(self, uid, token):
        value = files()
        value.accounts.by_uid.return_value = replace(ACCOUNT, uid=uid, gid=uid,
            name='fixture' + str(uid), home='/home/fixture' + str(uid))
        value.network.spec = NetworkSpec(uid, token)
        value.network.path = '/run/netns/' + value.network.spec.name
        value.plan.gid = uid
        value.plan.bus_name = 'karyo-resolve-bus-' + token
        value.plan.runtime_name = 'karyo-resolve-' + token
        value.plan.bus_address = 'unix:path=/run/' + value.plan.bus_name + '/bus'
        return TailscaleScope(Mock(files=value))

    def test_stock_service_selects_its_captured_network_and_resolver(self):
        scope = self.scope(1002, 'ab' * 16)
        values = dict(row.split('=', 1) for row in scope.properties())
        self.assertEqual(scope.unit.program, '/usr/sbin/tailscaled')
        self.assertEqual(values['NetworkNamespacePath'], scope.network.path)
        self.assertEqual(values['Environment'], 'DBUS_SYSTEM_BUS_ADDRESS=' + scope.files.plan.bus_address)
        self.assertIn(scope.files.plan.bus_name + '/bus:/run/dbus/system_bus_socket', values['BindReadOnlyPaths'])
        self.assertIn('-/run/tailscale', values['InaccessiblePaths'])
        self.assertIn('-/var/lib/tailscale', values['InaccessiblePaths'])
        self.assertEqual(values['CapabilityBoundingSet'], 'CAP_NET_ADMIN CAP_NET_RAW')
        OwnedUnit.properties(scope.properties())

    def test_new_client_projection_is_explicit_and_old_projection_is_unchanged(self):
        from karyo_profiles.user_manager import UserManagerScope
        value = files();value.plan.service_view = 'network-manager'
        value.plan.client_properties.return_value = ('InaccessiblePaths=-/run/nscd/socket',)
        old = UserManagerScope(value, network_client=True)
        new = UserManagerScope(value, network_client=True, stock_clients=True)
        self.assertNotIn(b'/run/tailscale', old.contents)
        self.assertIn(b'InaccessiblePaths=-/run/nscd/socket -/run/tailscale -/var/lib/tailscale', new.contents)
        self.assertEqual(UserManagerScope(value, network_client=True).contents, old.contents)

    def test_second_tunnel_is_rejected_before_launch(self):
        scope = self.scope(1002, 'ab' * 16)
        scope.network.contents = 'tunnel'
        scope.network._inventory.return_value = {'lo': {}, 'eth0': {}, 'wg0': {}}
        with self.assertRaises(ServiceError):scope.preflight()
        self.assertFalse(scope.unit.attempted)

    def test_instances_keep_stock_names_inside_distinct_captured_stacks(self):
        first, second = self.scope(1002, 'ab' * 16), self.scope(1003, 'cd' * 16)
        self.assertNotEqual(first.network.path, second.network.path)
        self.assertNotEqual(first.state.path, second.state.path)
        self.assertNotEqual(first.socket, second.socket)
        self.assertNotEqual(first.unit.name, second.unit.name)
        for scope in (first, second):
            self.assertIn('--tun=tailscale0', scope.arguments())
            self.assertIn('--socket=' + str(scope.socket), scope.arguments())
            self.assertIn('--state=' + str(scope.data / 'tailscaled.state'), scope.arguments())
            self.assertIn('--statedir=' + str(scope.data), scope.arguments())
            self.assertEqual(scope.state.path.parent.name, str(scope.network.spec.uid))


if __name__ == '__main__':
    unittest.main()
