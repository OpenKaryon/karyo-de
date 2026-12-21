# SPDX-License-Identifier: GPL-3.0-or-later
"""The outer authority cannot be inferred from an ordinary app receipt."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.chain_client import close_client
from karyo_profiles.chain_worker import validate_outer
from karyo_profiles.journal import JournalRetained
from karyo_profiles.worker_record import origin


class OuterReceiptTest(unittest.TestCase):
    def setUp(self):
        token = 'a' * 32
        self.account = SimpleNamespace(uid=1003, gid=1005)
        self.caller = dict(uid=1003, gid=1005, pid=456, start=72, network=[8, 20], mount=[8, 21],
                           executable=[7, 9], user=[8, 10], cgroup_node=[7, 11],
                           cgroup='/user.slice/user-1003.slice/karyo-outer-client-' + token + '.service')
        identifier = 'org.example.Carrier'
        resources = dict(interfaces=['test0'], nft_tables=[], route_tables=[], route_protocols=[], rule_tables=[])
        text = json.dumps(dict(id=identifier, version=1, revision='1', ready_seconds=15, cleanup_seconds=10,
                               stop_application=True, argv=['/usr/bin/test'], recover_argv=['/usr/bin/test'],
                               capabilities=[], resources=resources))
        digest = hashlib.sha256(text.encode()).hexdigest()
        self.client = dict(id=identifier, digest='c' * 64, worker=digest, pending=None,
                           caller=self.caller, invocation='b' * 32)
        self.record = dict(token=token, outer_client=self.client, activation_bus=dict(pending=None),
                           session={}, vpn_chain=dict(proof=dict(domains=dict(outer=[8, 20]))))
        self.worker = dict(version=1, request='e' * 32, origin=self.caller,
                           source=dict(bus='1' * 32, owner=':1.0', epoch='2' * 32, sender=':1.1', pid=23, start=70),
                           declaration=dict(text=text, sha256=digest, exe=[7, 9], recover_exe=[7, 9]),
                           phase='files-create', files=None, unit=None, endpoint=None, recovery=None)

    def test_exact_origin_and_single_matching_worker(self):
        workers = {'d' * 32: self.worker}
        current = dict(self.record, outer_workers=workers)
        validate_outer(current, self.account)
        for change in (dict(outer_workers={}), dict(outer_workers=dict(workers, **{'e' * 32: self.worker})),
                       dict(outer_client=dict(self.client, worker='d' * 64)),
                       dict(outer_client=dict(self.client, pending='stop')),
                       dict(outer_client=dict(self.client, caller=dict(self.caller, pid=457))),
                       dict(activation_bus=dict(pending='stop'))):
            with self.assertRaises(ValueError):
                validate_outer(dict(current, **change), self.account)

    def test_no_namespace_or_scope_substitution(self):
        validate_outer(self.record, self.account)
        with self.assertRaises(ValueError):
            origin(self.caller, 1003, [8, 20])
        for change in (dict(gid=1003), dict(network=[8, 22]),
                       dict(cgroup=self.caller['cgroup'].replace('1003', '1004')),
                       dict(cgroup=self.caller['cgroup'].replace('a' * 32, 'f' * 32))):
            with self.assertRaises(ValueError):
                validate_outer(dict(self.record, outer_client=dict(self.client, caller=dict(self.caller, **change))),
                               self.account)

    def test_unconfirmed_start_and_repeat_stop(self):
        pending = dict(self.client, pending='start', caller=None, invocation=None)
        validate_outer(dict(self.record, outer_client=pending), self.account)
        with self.assertRaises(ValueError):
            validate_outer(dict(self.record, outer_client=dict(pending, caller=self.caller)), self.account)
        closing = dict(self.record, outer_client=dict(self.client, pending='stop'))
        unit = Mock(closed=True)
        unit.cgroup_pids.return_value = []
        journal = Mock()
        journal.record.return_value = closing
        close_client(journal, self.record['token'], unit, self.client)
        remaining = dict(closing)
        del remaining['outer_client']
        journal.change.assert_called_once_with(closing, remaining)
        unit.cgroup_pids.return_value = [991]
        with self.assertRaises(JournalRetained):
            close_client(journal, self.record['token'], unit, self.client)
        journal.change.assert_called_once()

    def test_unacknowledged_client_cannot_be_relaunched_for_recovery(self):
        from karyo_profiles.chain_client import retire_outer
        journal = Mock()
        journal.record.return_value = dict(self.record, outer_client=dict(self.client, pending='start'))
        with patch('karyo_profiles.journal_dns.JournalDNS.restore_observers') as restore:
            with self.assertRaises(JournalRetained):
                retire_outer(journal, Mock(), self.account, Mock())
            restore.assert_not_called()
