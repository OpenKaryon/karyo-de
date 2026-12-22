# SPDX-License-Identifier: GPL-3.0-or-later
"""The direct activation peer alone can report a carrier transition."""
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class CarrierReportsTest(unittest.TestCase):
    def setUp(self):
        try:
            from karyo_profiles.worker_service import DesktopWorkers
        except ModuleNotFoundError as exc:
            if exc.name not in ('dbus', 'gi'):
                raise
            self.skipTest('Needs native worker bus bindings')
        service = self.service = DesktopWorkers.__new__(DesktopWorkers)
        service.lost = False
        service.carrier_pending = None
        self.report = Mock()
        service.outer = SimpleNamespace(transport=SimpleNamespace(report=self.report))
        self.instance = 'a' * 32
        self.request = 'b' * 32
        self.activation = dict(pending=False, cancelled=False, release=False, instance=self.instance,
                               context=SimpleNamespace(scope=service.outer), origin=object())
        service.requests = {(':1.2', self.request): self.activation}

    def send(self, phase='online', sender=':1.2', generation=1, serial=1):
        reply, error = Mock(), Mock()
        self.service.ReportCarrier(self.instance, generation, self.request, serial, 123, phase,
                                   reply, error, sender=sender)
        return reply, error

    def test_require_the_original_connection_and_active_request(self):
        for options in (dict(sender=':1.3'), dict(generation=2), dict(phase='unknown')):
            reply, error = self.send(**options)
            error.assert_called_once()
            reply.assert_not_called()
        self.service.outer = None
        self.send()[1].assert_called_once()
        self.report.assert_not_called()

    def test_disappearing_sender_cancels_the_queued_report(self):
        reply, error = self.send()
        self.service.name_changed(':1.2', ':1.2', '')
        self.service.dispatch_carrier()
        self.report.assert_not_called()
        error.assert_called_once()
        reply.assert_not_called()

    def test_sender_lost_between_uid_and_pid_retires_the_worker(self):
        from dbus.exceptions import DBusException
        from karyo_profiles.worker_collection import WorkerCollection
        from karyo_profiles.worker_origin import WorkerOrigin

        origin = WorkerOrigin.__new__(WorkerOrigin)
        origin.bus, origin.sender = Mock(), ':1.2'
        origin.pidfd, origin.cgroup_fd = 20, 21
        origin.identity = SimpleNamespace(uid=1001, pid=42, cgroup_node=(1, 2))
        query = origin.bus.get_object.return_value.get_dbus_method.return_value
        context = Mock()
        context.verify.side_effect = lambda require_active: origin.verify()
        workers = WorkerCollection(SimpleNamespace(journal=Mock()))
        workers.live[self.instance] = SimpleNamespace(context=context, unit=SimpleNamespace(pidfd=None))
        workers.record = Mock(return_value={'phase': None})
        workers.retire = Mock()
        node = SimpleNamespace(st_dev=1, st_ino=2)
        for error in ('NameHasNoOwner', 'NoReply'):
            with self.subTest(error=error), patch('select.select', return_value=([], [], [])), \
                    patch('os.fstat', return_value=node):
                workers.retire.reset_mock()
                query.side_effect = [1001, DBusException('lost sender', name='org.freedesktop.DBus.Error.' + error)]
                workers.poll()
                workers.retire.assert_called_once_with(self.instance)

    def test_stop_supersedes_an_undispatched_loss(self):
        reply, error = self.send('interrupted')
        self.send(serial=2)[1].assert_called_once()
        done, failed = self.send('stopped', serial=3)
        error.assert_called_once()
        reply.assert_not_called()
        self.report.assert_not_called()
        done.assert_not_called()
        self.service.dispatch_carrier()
        self.report.assert_called_once_with(self.activation['origin'], self.instance, self.request,
                                            3, 123, 'stopped')
        done.assert_called_once_with()
        failed.assert_not_called()

    def test_no_success_reply_on_failed_withdrawal(self):
        self.report.side_effect = RuntimeError('private detail')
        reply, error = self.send('stopped')
        self.service.dispatch_carrier()
        reply.assert_not_called()
        error.assert_called_once()
        self.assertNotIn('private detail', str(error.call_args.args[0]))
