# SPDX-License-Identifier: GPL-3.0-or-later
import copy
from dataclasses import replace
import os
import unittest

from test_journal import JournalFixture, SOURCE, WORK
from karyo_profiles.journal import JournalRetained
from karyo_profiles.journal_chain import validate_chain
from karyo_profiles.journal_network import restore_network


def pair(left, right):
    return [[left, right, '02:00:00:00:00:01'], [right, left, '02:00:00:00:00:02']]


NETWORK = {'namespace': [4, 201], 'indices': [7, 2], 'macs': ['02:00:00:00:00:01', '02:00:00:00:00:02']}
PROOF = {'domains': {'outer': [4, 202], 'inner': [4, 203], 'apps': [4, 204]},
         'links': {'physical': pair(3, 2), 'carrier': pair(3, 2), 'applications': pair(3, 2)}}


class RecordTest(unittest.TestCase):
    def test_quarantined_login_does_not_repeat_gateway_inspection_each_host_tick(self):
        from contextlib import nullcontext
        from unittest.mock import Mock, patch
        from karyo_profiles.journal_session import SessionRegistry
        from karyo_profiles.user_manager import ManagerPending

        token = 'ab' * 16
        store, journal = Mock(), Mock()
        store.locked.side_effect = lambda: nullcontext(store)
        journal.record.return_value = dict(token=token, vpn_chain={})
        registry = SessionRegistry(journal, store)
        registry.deferred.add(token)
        with (patch('karyo_profiles.journal_session.time.monotonic', return_value=2) as clock,
              patch.object(registry, 'restore_child', side_effect=[ManagerPending('Busy'), False]) as check,
              patch('karyo_profiles.journal_session.recover_profiles') as cleanup):
            registry.poll()
            clock.return_value = 6
            registry.poll()
            self.assertEqual(check.call_count, 1)
            cleanup.assert_not_called()
            clock.return_value = 7
            registry.poll()
            self.assertEqual(check.call_count, 2)
            cleanup.assert_called_once()
            self.assertFalse(registry.chain_retry)
            self.assertFalse(registry.deferred)

    def test_strict_and_optional_direct(self):
        for pending in (None, 'remove'):
            validate_chain(dict(pending=pending, proof=PROOF), NETWORK)
            links = dict(PROOF['links'], direct=pair(4, 4))
            validate_chain(dict(pending=pending, proof=dict(PROOF, links=links)), NETWORK)

    def test_reject_ambiguous_or_unpaired_receipts(self):
        for path, replacement in (
                (('domains', 'inner'), [4, 204]), (('domains', 'apps'), [4, 201]),
                (('domains', 'apps', 0), True), (('links', 'carrier', 0, 1), 11),
                (('links', 'physical'), pair(2, 2)), (('links', 'carrier', 0, 2), 'unknown'),
                (('links', 'direct'), pair(4, 2)), (('domains', 'extra'), [4, 205])):
            proof = copy.deepcopy(PROOF)
            node = proof
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = replacement
            with self.subTest(path=path), self.assertRaises(ValueError):
                validate_chain(dict(pending=None, proof=proof), NETWORK)

    def test_no_readiness_or_recovery_permissions_can_be_serialized(self):
        for proof in (dict(PROOF, active=True), dict(PROOF, endpoints=[]), dict(PROOF, path='old')):
            with self.assertRaises(ValueError):
                validate_chain(dict(pending=None, proof=proof), NETWORK)
        for pending, proof in (('create', PROOF), ('remove', None), (None, None)):
            with self.assertRaises(ValueError):
                validate_chain(dict(pending=pending, proof=proof), NETWORK)


@unittest.skipUnless(os.geteuid() == 0, 'root-owned host resource journal')
class JournalChainTest(JournalFixture, unittest.TestCase):
    def stage(self, pending=None):
        token = self.journal.begin(WORK, SOURCE)
        before = self.journal.record(token)
        layer = dict(pending=pending, proof=None if pending == 'create' else PROOF)
        current = dict(before, pending=None, network=NETWORK, vpn_chain=layer)
        self.journal.change(before, current)
        return current

    def test_reopen_and_reject_schema_downgrade(self):
        current = self.stage()
        self.reopen()
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 24)
        self.assertEqual(data['profiles'], [current])
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=23))
        with self.assertRaises(JournalRetained):
            restore_network(None, current)

    def stage_transports(self):
        from test_journal_dns import configuration, proof

        def view(role, index):
            key = 'applications' if role == 'apps' else role
            return dict(configuration(), view='chain-' + key, gid=WORK.gid, pending=None,
                        seed={'physical': None, 'servers': [], 'search': []},
                        files={'directory': [index, 3], 'files': {'bus.conf': [index, 4], 'resolved.conf': [index, 5]}},
                        bus=dict(proof(), pid=index, runtime=[[index, 6]]),
                        resolver=dict(proof(), pid=index + 1, namespace=PROOF['domains'][role],
                                      runtime=[[index, 7], [index, 8]]))

        current = self.stage()
        apps, outer, inner = view('apps', 100), view('outer', 200), view('inner', 300)
        active = dict(current, dns=apps, outer_dns=outer, inner_dns=inner)
        self.journal.change(current, active)
        self.reopen()
        return current, active

    def test_activation_bus_is_distinct_from_the_transport_resolvers(self):
        from test_journal_dns import proof
        _, active = self.stage_transports()
        unit = dict(proof(), namespace=PROOF['domains']['outer'], pid=991, runtime=[[45, 55]])
        bus = dict(pending=None, unit=unit, socket=[45, 56])
        pending = dict(active, activation_bus=dict(pending='start', unit=None, socket=None))
        running = dict(active, activation_bus=bus)
        self.journal.change(active, pending)
        self.journal.change(pending, running)
        self.reopen()
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 30)
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=29))
        for changed in (dict(bus, pending='start'), dict(bus, socket=None),
                        dict(bus, socket=unit['runtime'][0]),
                        dict(bus, unit=dict(unit, namespace=PROOF['domains']['inner'])),
                        dict(bus, unit=dict(unit, pid=active['outer_dns']['resolver']['pid'])),
                        dict(bus, unit=dict(unit, runtime=active['inner_dns']['bus']['runtime']))):
            with self.assertRaises(ValueError):
                self.journal.change(running, dict(running, activation_bus=changed))
        closing = dict(active, activation_bus=dict(bus, pending='stop'))
        self.journal.change(running, closing)
        self.journal.change(closing, active)

    def test_inner_service_requires_its_own_resolver_and_closed_control_plane(self):
        from test_journal_dns import proof
        current, active = self.stage_transports()
        service = dict(pending=None, declaration='org.example.Service', digest='c' * 64,
                       state={'directory': [9, 1], 'stamp': [9, 2], 'home': [9, 3]},
                       socket=[9, 4], unit=dict(proof(), namespace=PROOF['domains']['inner']))
        running = dict(active, inner_service=service)
        self.journal.change(active, running)
        self.reopen()
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 29)
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=28))
        for change in (dict(pending='operator-prepare'), dict(digest='stale'),
                       dict(unit=dict(service['unit'], namespace=PROOF['domains']['apps'])),
                       dict(unit=dict(service['unit'], pid=active['outer_dns']['bus']['pid']))):
            with self.assertRaises(ValueError):
                self.journal.change(running, dict(running, inner_service=dict(service, **change)))
        for invalid in (dict(current, inner_service=service),
                        dict(running, inner_dns=dict(active['inner_dns'], pending='resolver-stop'))):
            with self.assertRaises(ValueError):
                self.journal.change(running, invalid)
        self.journal.change(running, active)

    def test_transport_inventories_are_disjoint_and_retire_inside_out(self):
        current, active = self.stage_transports()
        apps, outer, inner = (active[k] for k in ('dns', 'outer_dns', 'inner_dns'))
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 28)
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=27))
        for changed in (dict(inner, view='chain-outer'), dict(inner, bus=apps['bus']),
                        dict(inner, resolver=outer['resolver']), dict(inner, files=apps['files']),
                        dict(inner, bus=dict(inner['bus'], runtime=outer['bus']['runtime']))):
            with self.assertRaises(ValueError):
                self.journal.change(active, dict(active, inner_dns=changed))
        for key in ('outer_dns', 'dns'):
            with self.assertRaises(ValueError):
                self.journal.change(active, {k: v for k, v in active.items() if k != key})
        parent = dict(current, dns=apps, outer_dns=outer)
        self.journal.change(active, parent)
        self.journal.change(parent, dict(current, dns=apps))

    def test_application_services_follow_only_the_captured_consumer(self):
        from test_journal_dns import configuration, proof

        current = self.stage()
        dns = dict(configuration(), view='chain-applications', gid=WORK.gid, pending=None,
                   seed={'physical': None, 'servers': [], 'search': []},
                   files={'directory': [2, 3], 'files': {'bus.conf': [2, 4], 'resolved.conf': [2, 5]}},
                   bus=proof(), resolver=dict(proof(), pid=127, namespace=[4, 204], runtime=[[1, 7], [1, 8]]))
        bus = dict(pending=None, unit=dict(proof(), pid=128, namespace=[4, 204]), socket=[1, 9])
        active = dict(current, dns=dns, host_bus=bus)
        self.journal.change(current, active)
        self.reopen()
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 25)
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=24))
        for namespace in ([4, 201], [4, 202], [4, 203], [4, 205]):
            for changes in (dict(host_bus=dict(bus, unit=dict(bus['unit'], namespace=namespace))),
                            dict(dns=dict(dns, resolver=dict(dns['resolver'], namespace=namespace)))):
                with self.assertRaises(ValueError):
                    self.journal.change(active, dict(active, **changes))
        for changed in (dict(dns, view='network-manager'), dict(dns, refresh={}),
                        dict(dns, seed=configuration()['seed'])):
            with self.assertRaises(ValueError):
                self.journal.change(active, dict(active, dns=changed))
        with self.assertRaises(ValueError):
            self.journal.change(active, dict(active, vpn_chain=dict(current['vpn_chain'], pending='remove')))
        forwarder = dict(pending=None, unit=dict(proof(), pid=129, namespace=[4, 204], runtime=[]))
        for changed in (dict(forwarder, pending='start'), dict(forwarder, zone='private.test'),
                        dict(forwarder, unit=dict(forwarder['unit'], namespace=[4, 203])),
                        dict(forwarder, unit=dict(forwarder['unit'], runtime=[[1, 2]]))):
            with self.assertRaises(ValueError):
                self.journal.change(active, dict(active, chain_dns=changed))
        running = dict(active, chain_dns=forwarder)
        self.journal.change(active, running)
        self.reopen()
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 26)
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=25))
        self.check_child_manager(running, active)
        self.journal.change(running, active)
        ordinary = dict(active)
        del ordinary['vpn_chain']
        with self.assertRaises(ValueError):
            self.journal.change(active, ordinary)
        self.assertEqual(self.journal.record(active['token']), active)

    def check_child_manager(self, running, active):
        manager = dict(pending='manager-prepare', manager=None, graphical=None, bus_view='host-proxy')
        child = dict(running, session=manager)
        for invalid in (dict(child, entry='main', source=None), dict(active, session=manager),
                        dict(child, chain_dns=dict(child['chain_dns'], pending='stop')),
                        dict(child, session={k: v for k, v in manager.items() if k != 'bus_view'})):
            with self.assertRaises(ValueError):
                self.journal.change(running, invalid)
        self.journal.change(running, child)
        self.reopen()
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 27)
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=26))
        self.journal.change(child, running)
        policy = dict(pending=None, directory=[2, 7], file=[2, 8])
        direct = dict(running, host_network_policy=policy)
        del direct['host_bus']
        installed = dict(direct, session={k: v for k, v in manager.items() if k != 'bus_view'})
        self.journal.change(running, direct)
        self.journal.change(direct, installed)
        self.reopen()
        data = self.journal.snapshot()
        self.assertEqual(data['schema'], 32)
        with self.assertRaises(ValueError):
            self.journal.validate(dict(data, schema=31))
        for invalid in (dict(installed, session=manager),
                        dict(installed, host_network_policy=dict(policy, pending='reload')),
                        dict(installed, host_bus=running['host_bus']),
                        {k: v for k, v in installed.items() if k != 'host_network_policy'}):
            with self.assertRaises(ValueError):
                self.journal.change(installed, invalid)
        self.journal.change(installed, direct)
        self.journal.change(direct, running)

    def test_pending_domain_mutation_blocks_new_allocation(self):
        self.stage('create')
        with self.assertRaises(JournalRetained):
            self.journal.begin(replace(WORK, name='additional', uid=1005), SOURCE)

    def test_cannot_share_domains_with_another_profile(self):
        current = self.stage()
        token = self.journal.begin(replace(WORK, name='additional', uid=1005), SOURCE)
        before = self.journal.record(token)
        with self.assertRaises(ValueError):
            self.journal.change(before, dict(before, pending=None, network=dict(NETWORK, namespace=[4, 202])))
        with self.assertRaises(ValueError):
            self.journal.change(before, dict(before, pending=None, network=dict(NETWORK, namespace=[4, 250]),
                                             vpn_chain=current['vpn_chain']))
        self.assertEqual(before, self.journal.record(token))

    def test_ordinary_consumers_and_removal_cannot_skip_the_chain(self):
        current = self.stage()
        for change in (dict(pending='remove'), dict(network=dict(NETWORK, contents='tunnel')), dict(dns={})):
            with self.assertRaises(ValueError):
                self.journal.change(current, dict(current, **change))
        self.assertEqual(current, self.journal.record(current['token']))
