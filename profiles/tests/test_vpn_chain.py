# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
from pathlib import Path
from ipaddress import IPv4Address
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.vpn_chain import ChainPolicy, ExitBinding, OuterState, PathGeneration, Transport
from karyo_profiles.vpn_chain_guard import CarrierGate, TransitGate
from karyo_profiles.vpn_chain_service import ServiceGate, Uplink


class VPNChainTest(unittest.TestCase):
    def setUp(self):
        self.data = dict(outer='org.example.Outer', inner='org.example.Inner', exit_group='group-1')
        self.strict = ChainPolicy.parse(self.data)
        self.fallback = replace(self.strict, outer_loss='direct-inner-only')
        self.path = PathGeneration(self.strict, Transport.THROUGH_OUTER, 'a' * 32)
        self.proof = ExitBinding(self.path, 'group-1', 'peer-1', exclusive=True, private_dns=True,
                                 ipv4_protected=True, ipv6_protected=True, tunnel_index=9)

    def test_unsafe_interface_revokes_the_previous_permit(self):
        gate = TransitGate(self.path, 7, IPv4Address('192.0.2.2'))
        for index in (None, True, 0, 1, 7, '9', 2**31):
            evidence = replace(self.proof, tunnel_index=index)
            self.assertEqual(gate.update(OuterState.UP, evidence), gate.close())
        self.assertNotEqual(gate.update(OuterState.UP, self.proof), gate.close())
        with self.assertRaises(ValueError):
            gate.replace_path(self.path)

    def test_service_never_authorizes_either_uplink_as_an_exit(self):
        apps = TransitGate(self.path, 7, IPv4Address('192.0.2.2'))
        carrier = Uplink(10, IPv4Address('198.51.100.1'))
        direct = Uplink(11, IPv4Address('203.0.113.1'))
        gate = ServiceGate(apps, carrier, direct)
        with self.assertRaises(ValueError):
            ServiceGate(apps, carrier, replace(direct, index=carrier.index))
        with self.assertRaises(ValueError):
            ServiceGate(apps, carrier, replace(direct, address=carrier.address))
        for index in (7, 10, 11):
            false_exit = replace(self.proof, tunnel_index=index)
            self.assertEqual(gate.update(OuterState.UP, false_exit), gate.update(OuterState.UP))
        self.assertNotEqual(gate.update(OuterState.UP, self.proof), gate.update(OuterState.UP))
        self.assertEqual(gate.update(OuterState.LOST, self.proof), gate.close())
        path = PathGeneration(self.fallback, Transport.DIRECT_INNER_ONLY, 'b' * 32)
        new, batch = gate.replace_path(path)
        self.assertLessEqual(max(len(batch), len(gate.install())), 4096)
        evidence = replace(self.proof, path=path)
        missing = replace(new, direct=None)
        self.assertEqual(missing.update(OuterState.LOST, evidence), missing.close())
        self.assertEqual(new.update(OuterState.UP, evidence), new.close())
        self.assertNotEqual(new.update(OuterState.LOST, evidence), new.update(OuterState.LOST))

    def test_carrier_never_grants_physical_forwarding(self):
        gate = CarrierGate(self.path, 7, IPv4Address('192.0.2.2'), 9)
        for index in (None, 1, 7, 9):
            self.assertEqual(gate.update(OuterState.UP, self.path, index), gate.close())
        self.assertNotEqual(gate.update(OuterState.UP, self.path, 11), gate.close())
        changed = replace(self.path, generation='b' * 32)
        self.assertEqual(gate.update(OuterState.UP, changed, 11), gate.close())
        self.assertEqual(gate.update(OuterState.LOST, self.path, 11), gate.close())
        path = PathGeneration(self.fallback, Transport.DIRECT_INNER_ONLY, 'b' * 32)
        fallback = replace(gate, path=path)
        for state in OuterState:
            self.assertEqual(fallback.update(state, path, 11), fallback.close())

    def test_strict_by_default(self):
        for state in (*OuterState, None, 'up'):
            expected = Transport.THROUGH_OUTER if state is OuterState.UP else Transport.BLOCKED
            self.assertIs(self.strict.transport(state), expected)
            self.assertEqual(self.path.permits_internet(state, self.proof), state is OuterState.UP)
        with self.assertRaises(ValueError):
            replace(self.path, transport=Transport.DIRECT_INNER_ONLY)

    def test_fallback_is_transport_only_and_never_implicit(self):
        for state in (OuterState.STARTING, OuterState.STOPPED, None, 'lost'):
            self.assertIs(self.fallback.transport(state), Transport.BLOCKED)
        mode = self.fallback.transport(OuterState.LOST)
        self.assertIs(mode, Transport.DIRECT_INNER_ONLY)
        direct = PathGeneration(self.fallback, mode, 'b' * 32)
        for observation in (None, self.proof, {'connected': True}):
            self.assertFalse(direct.permits_internet(OuterState.LOST, observation))
        fresh = replace(self.proof, path=direct)
        self.assertTrue(direct.permits_internet(OuterState.LOST, fresh))
        self.assertFalse(direct.permits_internet(OuterState.UP, fresh))
        recovered = replace(direct, transport=Transport.THROUGH_OUTER, generation='c' * 32)
        self.assertFalse(recovered.permits_internet(OuterState.UP, fresh))

    def test_failover_within_the_selected_group(self):
        second = replace(self.proof, peer='peer-2')
        self.assertTrue(self.path.permits_internet(OuterState.UP, second))
        for peer in ('', '*', None, 'a' * 129):
            self.assertFalse(self.path.permits_internet(OuterState.UP, replace(second, peer=peer)))

    def test_wrong_exit_and_ambiguous_routes(self):
        for group in ('', 'group-2', 'GROUP-1', None):
            self.assertFalse(self.path.permits_internet(OuterState.UP, replace(self.proof, exit_group=group)))
        for key in ('exclusive', 'private_dns', 'ipv4_protected', 'ipv6_protected'):
            for bad in (False, None, 1, 'true'):
                observation = replace(self.proof, **{key: bad})
                self.assertFalse(self.path.permits_internet(OuterState.UP, observation))

    def test_no_reuse_across_path_generations(self):
        for changed in (replace(self.path, generation='b' * 32),
                        replace(self.path, policy=self.fallback),
                        replace(self.path, transport=Transport.BLOCKED)):
            self.assertFalse(changed.permits_internet(OuterState.UP, self.proof))
        closed = replace(self.path, transport=Transport.BLOCKED)
        self.assertFalse(closed.permits_internet(OuterState.STOPPED, replace(self.proof, path=closed)))

    def test_malformed_configuration_never_downgrades(self):
        for changes in (dict(outer_loss='allow'), dict(outer_loss=None), dict(direct=True),
                        dict(exit_peer='peer-1'), dict(inner=self.data['outer']), dict(exit_group=''), dict(exit_group='*'),
                        dict(exit_group='a' * 129), dict(inner='/usr/bin/other')):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                ChainPolicy.parse({**self.data, **changes})
        for key in self.data:
            with self.assertRaises(ValueError):
                ChainPolicy.parse({k: v for k, v in self.data.items() if k != key})
