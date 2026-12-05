# SPDX-License-Identifier: GPL-3.0-or-later
"""Ordinary CLI selection and durable stock-service ownership models."""
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.stock_services import StockService, validate_stock
from karyo_profiles.tailscale_client import command
from karyo_profiles.dispatcher import operation
from test_network_service_recovery import WorkerRecoveryTest
from test_journal_dns import proof


class StockCLI(unittest.TestCase):
    def test_ordinary_command_uses_fixed_activation_and_own_socket(self):
        run, read = Mock(), Mock()
        run.return_value = SimpleNamespace(returncode=0, stdout='{"version":1}')
        select = Mock(return_value='/run/private/tailscaled.sock')
        args = command(['set', '--hostname=qa'], {}, context=lambda env:'own-hint', read=read, run=run, select=select)
        self.assertEqual(args, ['/usr/bin/tailscale', '--socket=/run/private/tailscaled.sock', 'set', '--hostname=qa'])
        self.assertEqual(read.call_args_list, [unittest.mock.call('own-hint')]*2)
        self.assertEqual(run.call_args.args[0], ['/usr/bin/pkexec','/usr/libexec/karyo/desktop-tailscale-start'])
        select.assert_called_once_with({'version':1}, 'own-hint')

    def test_version_needs_no_daemon_and_failure_has_no_host_fallback(self):
        run = Mock()
        self.assertEqual(command(['version'], {}, run=run), ['/usr/bin/tailscale','version'])
        run.assert_not_called()
        with self.assertRaises(PermissionError):command(['status'], {}, context=lambda env:'', run=run)
        run.assert_not_called()
        run.return_value = SimpleNamespace(returncode=1, stdout='')
        with self.assertRaises(RuntimeError):command(['status'], {}, context=lambda env:'own', read=Mock(), run=run)
        self.assertEqual(run.call_count, 1)

    def test_own_selection_cannot_be_overridden_by_cli_flags(self):
        for flag in ('--socket=/run/tailscale/tailscaled.sock', '-socket=/run/shared', '--socket', '-socket'):
            with self.assertRaises(ValueError):command(['status', flag], {})

    def test_workspace_operation_has_no_forwarded_identity_fields(self):
        self.assertEqual(operation({'version':1,'operation':'tailscale-start'}), ('tailscale-start',None))
        with self.assertRaises(ValueError):operation({'version':1,'operation':'tailscale-start','uid':1000})


class StockJournal(WorkerRecoveryTest):
    # Reuse actual root-owned journal setup; inherited NM regression cases also
    # check that an absent optional collection leaves its older schema alone.
    def stock_receipt(self):
        return {'pending':None,'state':{'directory':[3,10],'stamp':[3,11],'home':[3,12]},
                'unit':dict(proof(), invocation='ba'*16, pid=654, start=987),'socket':[3,13]}

    def test_collection_roundtrips_with_its_namespace_and_schema(self):
        owner = self.owner()
        owner.update(stock={'tailscale':self.stock_receipt()})
        self.assertEqual(self.journal.snapshot()['schema'],22)
        self.reopen()
        self.assertEqual(self.journal.record(self.token)['network_service']['stock'], {'tailscale':self.stock_receipt()})
        value = self.journal.snapshot();value['schema']=21
        with self.assertRaises(ValueError):self.journal.validate(value)

    def test_pending_discovery_is_deferred_to_the_monitor_recovery_handler(self):
        owner = self.owner();owner.update(stock={'tailscale':self.stock_receipt()})
        with patch.object(StockService, 'restore', side_effect=RuntimeError('retained')) as restore:
            self.assertTrue(owner.stock_failed())
            restore.assert_not_called()
            with self.assertRaises(RuntimeError):owner.refresh_stock()
            restore.assert_called_once_with(owner)

    def test_stock_namespace_must_agree_with_the_captured_parent(self):
        stock = self.stock_receipt();stock['unit']['namespace']=[7,8]
        with self.assertRaises(ValueError):self.owner().update(stock={'tailscale':stock})

    def test_unacknowledged_start_can_not_claim_a_worker(self):
        stock = self.stock_receipt();stock.update(pending='service-start',unit=None,socket=None)
        validate_stock({'tailscale':stock})
        stock['unit']=proof()
        with self.assertRaises(ValueError):validate_stock({'tailscale':stock})

    def test_closed_stock_is_removed_from_the_live_owner_cache(self):
        owner = self.owner(); owner.update(stock={'tailscale': self.stock_receipt()})
        stock = object.__new__(StockService); stock.owner = owner; stock.kind = 'tailscale'
        stock.scope = Mock(); stock.scope.unit.closed = True
        stock.scope.unit.info.return_value = {'LoadState': 'not-found'}
        stock.scope.directory = Path('/nonexistent-karyo-stock-fixture')
        owner.stock = stock
        with patch('karyo_profiles.stock_services.state_receipt', return_value=stock.record()['state']):
            stock.close()
        self.assertIsNone(owner.stock)
        self.assertIsNone(owner.stock_service())
        self.assertNotIn('stock', self.journal.record(self.token)['network_service'])
        stock.scope.release_handles.assert_called_once()

    def test_stock_retirement_precedes_the_base_worker(self):
        owner = self.owner();owner.update(stock={'tailscale':self.stock_receipt()})
        before=self.journal.record(self.token);after=deepcopy(before);after.pop('main_login');self.journal.change(before,after)
        stock=Mock()
        def retire():
            value=self.journal.record(self.token)['network_service'].copy();value.pop('stock')
            before=self.journal.record(self.token);self.journal.change(before,dict(before,network_service=value))
        stock.close.side_effect=retire
        owner.stock=stock
        owner.close()
        stock.close.assert_called_once()
        self.assertNotIn('network_service',self.journal.record(self.token))


if __name__ == '__main__':unittest.main()
