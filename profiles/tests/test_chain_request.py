# SPDX-License-Identifier: GPL-3.0-or-later
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles import chain_request as request
from karyo_profiles.logind import Session
from karyo_profiles.switching import ProviderUnavailable
from test_switching import HOME, WORK


class RequestTest(unittest.TestCase):
    def setUp(self):
        self.peer = Mock()
        self.peer.verify.return_value = WORK
        self.peer.identity.session = ('w1', WORK.uid, WORK.name, 9)
        self.peer.identity.pid = 654
        self.login = Session('w1', WORK.name, WORK.uid, 9, True)
        self.child = Mock(token='child', closed=False, outer_client=None)
        self.child.manager.account = WORK
        self.child.graph.identity.login = self.login
        self.sessions = self.child.manager.sessions.get
        self.sessions.return_value = self.login
        self.plan = Mock(account=WORK, outer_digest='b' * 64, inventory_digest='a' * 64)
        self.registry = Mock(chain_plans={WORK.uid: self.plan}, profiles={'child': self.child},
                             returned=set(), deferred=set())
        self.registry.store._locked = True
        self.accounts = Mock()
        self.accounts.by_uid.return_value = WORK
        self.enterContext(patch.object(request, 'host_controller'))
        self.enterContext(patch.object(request, 'require_current'))
        self.enterContext(patch.object(request, 'ready'))
        self.resolver = self.enterContext(patch.object(request, 'resolver', return_value={'directory': [1, 2]}))
        self.view = self.enterContext(patch.object(request, 'application_view', return_value=Mock(identity=(4, 5))))
        self.namespace = self.enterContext(patch.object(request, 'namespace', return_value=nullcontext()))
        system = self.enterContext(patch.object(request, 'os'))
        system.stat.return_value = Mock(st_dev=1, st_ino=2)
        self.service = Mock()
        self.enterContext(patch.dict(sys.modules, {'karyo_profiles.worker_service': self.service}))
        self.launch = self.service.DesktopWorkers.for_outer

    def start(self):
        return request.activate(self.peer, self.registry, self.accounts)

    def test_result_exposes_only_launch_acknowledgment(self):
        self.assertEqual(self.start(), {'version': 1, 'started': True})
        self.launch.assert_called_once_with(self.registry, self.child, self.plan.outer_digest)
        self.namespace.assert_called_with(path='/proc/654/ns/net', expected=(4, 5))
        self.assertEqual(self.namespace.call_count, 2)
        self.launch.return_value.outer.current.assert_called_once_with()

    def test_ordinary_or_transient_session_cannot_launch(self):
        self.plan.inventory_digest = None
        with self.assertRaises(ProviderUnavailable):
            self.start()
        self.peer.verify.return_value = HOME
        with self.assertRaises(ProviderUnavailable):
            self.start()
        self.launch.assert_not_called()

    def test_wrong_seat_or_resolver_never_launches(self):
        for state in (dict(locked=True), dict(active=False), dict(vt=8), dict(id='w2')):
            self.sessions.return_value = replace(self.login, **state)
            with self.assertRaises(PermissionError):
                self.start()
        self.sessions.return_value = self.login
        self.resolver.return_value = {'directory': [1, 3]}
        with self.assertRaises(PermissionError):
            self.start()
        self.launch.assert_not_called()

    def test_recheck_retires_just_started_client_on_seat_loss(self):
        self.sessions.side_effect = [self.login, replace(self.login, active=False)]
        with self.assertRaises(PermissionError):
            self.start()
        self.launch.return_value.outer.close.assert_called_once_with()
