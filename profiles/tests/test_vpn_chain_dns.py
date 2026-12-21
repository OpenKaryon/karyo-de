# SPDX-License-Identifier: GPL-3.0-or-later
from dataclasses import replace
from ipaddress import ip_address
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.vpn_chain_dns import ChainDNS


class ChainDNSTest(unittest.TestCase):
    def setUp(self):
        self.target = ip_address('192.0.2.2')
        self.plan = ChainDNS('peer.test', ip_address('198.51.100.10'), (('host.peer.test', self.target),))

    def test_explicit_upstream_and_closed_zone(self):
        lines = self.plan.configuration().splitlines()
        for rule in (b'no-resolv', b'no-hosts', b'no-poll', b'listen-address=127.0.0.1',
                     b'local=/peer.test/', b'host-record=host.peer.test,192.0.2.2',
                     b'local=/2.2.0.192.in-addr.arpa/', b'cache-size=0'):
            self.assertIn(rule, lines)
        self.assertEqual([rule for rule in lines if rule.startswith(b'server=')], [b'server=198.51.100.10'])
        empty = replace(self.plan, records=()).configuration()
        self.assertIn(b'local=/peer.test/', empty)
        self.assertNotIn(b'host-record', empty)

    def test_no_implicit_or_special_resolver(self):
        for target in ('127.0.0.1', '0.0.0.0', '224.0.0.1', '169.254.0.1', '::1', '192.0.2.2'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                replace(self.plan, upstream=ip_address(target))

    def test_reject_ambiguous_names_and_untrusted_directives(self):
        for zone in ('test', '.', 'a.local', 'in-addr.arpa', 'a.12', 'peer.test.', 'bad/test', None):
            with self.subTest(zone=zone), self.assertRaises(ValueError):
                replace(self.plan, zone=zone)
        for name in ('host.anotherpeer.test', 'peer.test', 'x..peer.test', 'x\nserver=x.peer.test',
                     'x,y.peer.test', '*.*.peer.test', 'a' * 64 + '.peer.test'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                replace(self.plan, records=((name, self.target),))
        with self.assertRaises(ValueError):
            replace(self.plan, records=self.plan.records * 2)
        with self.assertRaises(ValueError):
            replace(self.plan, records=[('host.peer.test', self.target)])
