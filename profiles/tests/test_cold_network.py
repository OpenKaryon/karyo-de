# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import nullcontext, redirect_stderr
from copy import deepcopy
from dataclasses import asdict
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from karyo_profiles.cold_network import ColdNetwork, initial_seed, attach_cold
from karyo_profiles.dns import DNSSeed
from karyo_profiles.dns_refresh import encoded
from karyo_profiles.journal_dns_record import seed
from karyo_profiles.journal_network import JournalNetwork
from karyo_profiles.networks import NetworkSpec, NetworkError
from test_journal_forwarding import Journal, base_record, PHYSICAL


class Kernel:
    def __init__(self, spec):self.spec=spec;self.table=None;self.calls=[]
    def run(self,*arguments,input_data=None):
        self.calls.append((arguments,input_data))
        assert arguments[0]=='/usr/sbin/nft'
        if arguments[1:]==('-j','list','tables'):
            return json.dumps({'nftables':[] if self.table is None else [self.table[0]]})
        if arguments[1:4]==('-j','list','table'):
            if self.table is None:raise NetworkError('Table absent')
            return json.dumps({'nftables':deepcopy(self.table)})
        if arguments[1:]==('-f','-'):
            assert b' drop' in input_data and b'masquerade' not in input_data
            name='karyo_cold_'+self.spec.token
            self.table=[{'table':{'family':'inet','name':name,'comment':self.spec.alias+':cold','handle':40}},
                {'chain':{'family':'inet','table':name,'name':'forward','handle':41,'type':'filter','hook':'forward','prio':-10,'policy':'accept'}},
                {'rule':{'family':'inet','table':name,'chain':'forward','handle':42,'expr':[{'match':{'op':'==','left':{'meta':{'key':'iifname'}},'right':self.spec.interface}},{'drop':None}]}},
                {'rule':{'family':'inet','table':name,'chain':'forward','handle':43,'expr':[{'match':{'op':'==','left':{'meta':{'key':'oifname'}},'right':self.spec.interface}},{'drop':None}]}}]
            return ''
        if arguments[1:4]==('delete','table','inet'):
            assert arguments[-1]=='40';self.table=None;return ''
        raise AssertionError(arguments)


class ColdEntryTest(unittest.TestCase):
    def fresh(self):
        spec=NetworkSpec(1002,'ab'*16);kernel=Kernel(spec)
        network=SimpleNamespace(spec=spec,command=kernel,_empty=Mock(),verify=Mock())
        journal=Journal(base_record(spec));wrapped=JournalNetwork(journal,network)
        return journal,wrapped,kernel

    def test_unavailable_carrier_yields_a_private_empty_dns_seed(self):
        command=SimpleNamespace(bounded=lambda seconds:nullcontext())
        dns=Mock()
        with redirect_stderr(io.StringIO()):
            value=initial_seed(command,physical=Mock(side_effect=NetworkError('No carrier')),dns=dns)
        self.assertEqual(value,DNSSeed(None,()))
        self.assertEqual(seed(encoded(value)),value)
        dns.assert_not_called()

    def test_cold_start_restores_without_recreating_namespace_or_barrier(self):
        journal,wrapped,kernel=self.fresh()
        scope=ColdNetwork.start(journal,wrapped)
        before=deepcopy(journal.current)
        creations=sum(args[1:]==('-f','-') for args,data in kernel.calls)
        wrapped.network._empty.reset_mock()
        ColdNetwork.restore(journal,wrapped).verify()
        wrapped.network._empty.assert_not_called()
        self.assertEqual(journal.current,before)
        self.assertEqual(sum(args[1:]==('-f','-') for args,data in kernel.calls),creations)
        self.assertNotIn('forwarding',journal.current)

    def test_offline_retirement_releases_only_its_captured_barrier(self):
        journal,wrapped,kernel=self.fresh()
        ColdNetwork.start(journal,wrapped).close()
        self.assertIsNone(kernel.table)
        self.assertNotIn('cold_network',journal.current)
        self.assertEqual(journal.current,base_record(wrapped.network.spec))

    def test_failed_attachment_keeps_the_guard_and_resolver_available_for_retry(self):
        journal,wrapped,kernel=self.fresh();ColdNetwork.start(journal,wrapped)
        scope=SimpleNamespace(journal=journal,network=wrapped,token=wrapped.token,
            forwarding=None,verify_consumers=Mock(),dns=SimpleNamespace(services=SimpleNamespace(verify=Mock())))
        with patch('karyo_profiles.journal_forwarding.JournalForwarding.start',side_effect=RuntimeError('Carrier disappeared')):
            with self.assertRaisesRegex(RuntimeError,'Carrier disappeared'):
                attach_cold(scope,DNSSeed(PHYSICAL,('192.0.2.53',)))
        ColdNetwork.restore(journal,wrapped).verify()
        self.assertIsNotNone(kernel.table)
        self.assertIsNone(scope.forwarding)
        self.assertNotIn('forwarding',journal.current)
        ColdNetwork.restore(journal,wrapped).close()

    def test_late_carrier_keeps_drop_until_forwarding_and_dns_are_ready(self):
        journal,wrapped,kernel=self.fresh();ColdNetwork.start(journal,wrapped)
        # Coordination model only. Actual native forwarding/DNS receipts have
        # their own tests and installed late-carrier acceptance remains required.
        journal.change=lambda before,after:setattr(journal,'current',deepcopy(after))
        journal.current['dns']={'seed':encoded(DNSSeed(None,()))}
        forwarding=SimpleNamespace(verify=Mock())
        scope=SimpleNamespace(journal=journal,network=wrapped,token=wrapped.token,
            forwarding=None,verify_consumers=Mock(),dns=SimpleNamespace(services=SimpleNamespace(verify=Mock())))
        desired=DNSSeed(PHYSICAL,('192.0.2.53',))
        def create(*args,**kwargs):
            self.assertIsNotNone(kernel.table)
            self.assertIs(kwargs['barrier'].network,wrapped.network)
            journal.current['forwarding']={'pending':None}
            return forwarding
        def refresh(*args,**kwargs):
            self.assertIsNotNone(kernel.table)
            journal.current['dns']['seed']=encoded(desired)
        with patch('karyo_profiles.journal_forwarding.JournalForwarding.start',side_effect=create),patch('karyo_profiles.route_refresh.refresh_routes',side_effect=refresh):
            self.assertTrue(attach_cold(scope,desired))
        self.assertIsNone(kernel.table)
        self.assertNotIn('cold_network',journal.current)
        self.assertIs(scope.forwarding,forwarding)


if __name__=='__main__':unittest.main()
