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
