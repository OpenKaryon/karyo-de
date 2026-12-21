# SPDX-License-Identifier: GPL-3.0-or-later
"""Installed native service declarations and ordinary journal compatibility."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from karyo_profiles.service_declaration import load, load_inner
from karyo_profiles.stock_services import validate_stock
from karyo_profiles.dispatcher import operation
from test_stock_services import StockJournal


@unittest.skipUnless(os.geteuid()==0,'root-installed declaration fixtures')
class InstalledServiceTest(unittest.TestCase):
    def test_native_arguments_select_only_captured_context_paths(self):
        with tempfile.TemporaryDirectory(dir='/root') as temporary:
            path=Path(temporary)/'org.example.Vpn.json'
            value={'schema':1,'id':'org.example.Vpn','executable':'/usr/bin/python3',
                'arguments':['--state={state}/config.json','--socket={socket}', '--allow-group={gid}'],
                'socket':'daemon.sock','workstation_only':True}
            path.write_text(json.dumps(value));path.chmod(0o644)
            result=load('org.example.Vpn',directory=path.parent)
            self.assertEqual(result.render(state='/state',runtime='/runtime',socket='/runtime/daemon.sock', gid=1234),
                ('--state=/state/config.json','--socket=/runtime/daemon.sock','--allow-group=1234'))
            self.assertTrue(result.workstation_only)
            value['state_directory']='/var/lib/example-service';path.write_text(json.dumps(value))
            self.assertEqual(load('org.example.Vpn',directory=path.parent).state_directory,'/var/lib/example-service')
            value['state_directory']='/var/lib/dpkg';path.write_text(json.dumps(value))
            with self.assertRaises(ValueError):load('org.example.Vpn',directory=path.parent)
            value.pop('state_directory')
            value['arguments']=['--state={caller_selected_path}'];path.write_text(json.dumps(value))
            with self.assertRaises(ValueError):load('org.example.Vpn',directory=path.parent)

    def test_inner_service_has_separate_declarations_and_typed_options(self):
        import hashlib
        with tempfile.TemporaryDirectory(dir='/root') as temporary:
            path = Path(temporary) / 'org.example.Inner.json'
            options = {'QA_CACHE': False, 'QA_STATE': '{state}', 'QA_RUNTIME': '{runtime}'}
            value = dict(schema=2, id=path.stem, executable='/usr/bin/python3',
                         arguments=['--socket={socket}'], socket='api.sock', workstation_only=True,
                         environment=options, empty_config='example')

            def publish(data):
                path.write_text(json.dumps(data))
                return hashlib.sha256(path.read_bytes()).hexdigest()

            digest = publish(value)
            definition = load_inner(path.stem, directory=path.parent, expected=digest)
            self.assertEqual(definition.environment, ('QA_CACHE=false', 'QA_RUNTIME={runtime}', 'QA_STATE={state}'))
            with self.assertRaises(ValueError):
                load(path.stem, directory=path.parent)
            publish(dict(value, workstation_only=False))
            with self.assertRaises(ValueError):
                load_inner(path.stem, directory=path.parent, expected=digest)
            for updates in (dict(environment={'DBUS_SYSTEM_BUS_ADDRESS': False}),
                            dict(environment={'QA_STATE': '/var/lib/example'}),
                            dict(environment={'QA_CACHE': 0}), dict(empty_config='../etc'),
                            dict(arguments=['--socket=/run/demo.sock']), dict(schema=1)):
                with self.subTest(change=updates), self.assertRaises(ValueError):
                    load_inner(path.stem, directory=path.parent, expected=publish(dict(value, **updates)))

    def test_current_native_operation_does_not_accept_a_selected_account(self):
        self.assertEqual(operation({'version':1,'operation':'service-start','id':'org.example.Vpn'}),
                         ('service-start','org.example.Vpn'))
        with self.assertRaises(ValueError):
            operation({'version':1,'operation':'service-start','id':'org.example.Vpn','user':'another'})


class RegisteredJournal(StockJournal):
    def test_registered_collection_roundtrips_with_its_fixed_declaration(self):
        record=self.stock_receipt();record.update(declaration='org.example.Vpn',digest='a'*64)
        validate_stock({'registered':record})
        owner=self.owner();owner.update(stock={'registered':record});self.reopen()
        self.assertEqual(self.journal.record(self.token)['network_service']['stock'],{'registered':record})
        self.assertEqual(self.journal.snapshot()['schema'],23)
        previous=self.journal.snapshot();previous['schema']=22
        with self.assertRaises(ValueError):self.journal.validate(previous)

if __name__=='__main__':unittest.main()
