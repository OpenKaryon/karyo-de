# SPDX-License-Identifier: GPL-3.0-or-later
"""Protected child installation in a private root filesystem."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_provision import FixtureBackend
from karyo_profiles.chain_provision import ChainSeed, verify_installed
from karyo_profiles.model import Ownership
from karyo_profiles.provision import AccountProvisioner, CreationError
from karyo_profiles.storage import ConfigStore
from karyo_profiles.switching import ProviderUnavailable
from karyo_profiles.vpn_chain import ChainPolicy


def launch():
    return dict(schema=1, outer_sha256='a'*64, inner_sha256='b'*64,
                links=dict(physical='10.21.1.0/30', carrier='10.21.2.0/30',
                           applications='10.21.3.0/30', direct='10.21.4.0/30'),
                dns=dict(zone='group.test', upstream='198.51.100.3', records=[['host.group.test', '192.0.2.3']]),
                recovery=[['tcp', '192.0.2.1', 1234]])


class SeedTest(unittest.TestCase):
    def test_exact_input_and_bounded_values(self):
        row = launch()
        links = row['links']
        for fields in (dict(schema=True), dict(user='other'), dict(inner_sha256='not-a-digest'),
                       dict(links=dict(links, direct=links['carrier'])), dict(links=dict(links, physical='10.231.0.0/30')),
                       dict(links=dict(links, direct='192.0.2.0/30')), dict(links=dict(links, applications='10.1.1.0/24')),
                       dict(recovery=[]), dict(recovery=[['tcp', 1234, 80]]), dict(recovery=[['udp','192.0.2.1',True]]),
                       dict(dns=dict(row['dns'], records=[['outside.test','192.0.2.3']])),
                       dict(dns=dict(row['dns'], records=[['x.group.test','10.21.2.2']]))):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                ChainSeed.parse(json.dumps(dict(row, **fields)).encode())
        for data in (b'{"schema":1,' + json.dumps(row).encode()[1:], b' ' * 65536 + json.dumps(row).encode()):
            with self.assertRaises(ValueError):
                ChainSeed.parse(data)


@unittest.skipUnless(os.geteuid() == 0, 'Root-owned configuration')
class InstallTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir='/root')))
        self.store = ConfigStore(root/'config', root/'legacy', root/'run')
        self.original = Ownership.parse('main work\n')
        with self.store.locked():
            self.store.save_ownership(self.original)
        self.backend = FixtureBackend(self.store)
        self.provision = AccountProvisioner(self.store, self.backend)
        self.seed = ChainSeed.parse(json.dumps(launch()).encode())
        self.path = root/'config/chain-launch.d/lab.json'
        self.inner = self.enterContext(patch('karyo_profiles.chain_inventory.load_inner'))
        self.inner.return_value.workstation_only = True
        self.outer = self.enterContext(patch('karyo_profiles.chain_inventory.OuterPackage.load'))

    def create(self, mode='block', workstation=True):
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa', mode)
        return self.provision.add(1000, 'Lab', name='lab', workstation=workstation,
                                  vpn_chain=policy, chain_seed=self.seed)

    def test_bound_and_selectable_at_activation(self):
        activate = self.backend.activate

        def check(pending, settings, *rest):
            verify_installed(self.store, pending.account, settings, self.seed)
            self.assertEqual(settings.next_outer_loss, 'block')
            self.assertTrue(settings.workstation)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads(self.path.read_bytes())['links'], launch()['links'])
            activate(pending, settings, *rest)

        self.backend.activate = check
        self.create()
        self.inner.assert_called_with('org.example.Inner', expected='b'*64)
        self.outer.assert_called_with('org.example.Outer', 'a'*64)
        self.assertIsNone(self.store.settings('work').vpn_chain)

    def test_missing_package_or_existing_file_prevents_creation(self):
        with self.assertRaises(ProviderUnavailable):
            self.create(workstation=False)
        self.outer.side_effect = PermissionError('changed')
        with self.assertRaises(PermissionError):
            self.create()
        self.outer.side_effect = None
        self.path.parent.mkdir()
        self.path.write_bytes(b'old')
        with self.assertRaises(FileExistsError):
            self.create()
        self.assertEqual(self.path.read_bytes(), b'old')
        self.assertFalse(self.backend.events)

    def test_rollback_new_unactivated_account(self):
        self.backend.activation_failure = True
        with self.assertRaises(CreationError) as error:
            self.create('direct-inner-only')
        self.assertFalse(error.exception.retained)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.store.has_settings('lab'))
        self.assertEqual(self.store.ownership(), self.original)

    def test_retain_changed_inventory(self):
        def changed(*args):
            self.path.write_bytes(b'changed')
            raise OSError
        self.backend.activate = changed
        with self.assertRaises(CreationError) as error:
            self.create()
        self.assertTrue(error.exception.retained)
        self.assertIn('lab', self.backend.expired)
        self.assertEqual(self.path.read_bytes(), b'changed')
        self.assertIsNotNone(self.store.settings('lab').vpn_chain)
