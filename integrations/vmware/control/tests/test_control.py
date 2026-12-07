import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('vmware_control', Path(__file__).resolve().parents[1] / 'control.py')
control = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = control
spec.loader.exec_module(control)
CGROUP = '/user.slice/user-1000.slice/session-1.scope'
GOOD = '81 42 0:37 / /run/vmblock-fuse rw - fuse.vmware-vmblock vmware-vmblock rw\n'


def actor(pid, parent=1, uid=1000, kind='', cgroup=CGROUP, state='S', start=100):
    return control.Process(pid, parent, uid, start, state, cgroup, kind)


class MountSelectionTest(unittest.TestCase):
    def test_exact_vmware_mount_is_selected(self):
        self.assertEqual(control.connection(GOOD), {'mount_id': '81', 'connection': '37'})
        self.assertIsNone(control.connection(''))

    def test_wrong_mount_stacked_mount_and_non_ascii_device_are_rejected(self):
        for value in (GOOD.replace('fuse.vmware-vmblock', 'fuse.sshfs'), GOOD + GOOD,
                      GOOD.replace('0:37', '0:٣٧'), GOOD.replace(' / /run', ' /sub /run')):
            with self.assertRaises(RuntimeError):
                control.connection(value)

    def test_changed_connection_is_never_aborted(self):
        with (patch.object(control, 'mount_connection', side_effect=[{'mount_id': '81', 'connection': '37'},
                    {'mount_id': '82', 'connection': '38'}]), patch.object(control.os, 'open', return_value=123) as opened,
             patch.object(control.os, 'close')):
            with self.assertRaisesRegex(RuntimeError, 'changed before abort'):
                control.recover_mount()
            self.assertEqual(opened.call_count, 1)


class OwnershipTest(unittest.TestCase):
    def test_only_captured_coordinator_descendants_and_its_vmusr_are_selected(self):
        rows = [actor(10, kind=control.AGENTS[0]), actor(11, 10), actor(12, 11),
                actor(15, kind='vmusr'), actor(20), actor(30, uid=0)]
        self.assertEqual({p.pid for p in control.selected(rows, 1000, CGROUP)}, {10, 11, 12, 15})

    def test_another_users_or_another_sessions_vmusr_is_not_killed(self):
        for other in (actor(20, uid=1001, kind='vmusr'), actor(20, kind='vmusr', cgroup='/other')):
            with self.assertRaisesRegex(RuntimeError, 'Another session owns VMware'):
                control.selected([actor(10, kind=control.AGENTS[0]), other], 1000, CGROUP)

    def test_pid_reuse_is_not_signalled(self):
        original = actor(10)
        with (patch.object(control.os, 'pidfd_open', return_value=123), patch.object(control.os, 'close'),
             patch.object(control, 'process', return_value=actor(10, start=101)),
             patch.object(control.signal, 'pidfd_send_signal') as send):
            control.send(original, signal.SIGTERM)
            send.assert_not_called()

    def test_pidfd_identity_is_used_for_real_signals(self):
        if sys.platform != 'linux' or not hasattr(os, 'pidfd_open'):
            self.skipTest('native Linux pidfd')
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])
        try:
            captured = control.process(child.pid)
            control.send(captured, signal.SIGTERM)
            self.assertEqual(child.wait(timeout=3), -signal.SIGTERM)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


class LifecycleTest(unittest.TestCase):
    def test_restart_unfreezes_coordinator_even_when_mount_recovery_fails(self):
        agent, worker = actor(10, kind=control.AGENTS[0]), actor(11, 10, kind='vmusr')
        with (patch.object(control, 'send') as send, patch.object(control, 'wait_paused'),
             patch.object(control, 'processes', return_value=[agent, worker]), patch.object(control, 'wait_stopped', return_value=False),
             patch.object(control, 'recover_mount', side_effect=RuntimeError('fixture'))):
            with self.assertRaisesRegex(RuntimeError, 'fixture'):
                control.stop_workers([agent, worker], reset=True)
            self.assertEqual(send.call_args_list[-1].args, (agent, signal.SIGCONT))

    def test_healthy_stop_does_not_abort_unrelated_file_mounts(self):
        agent, worker = actor(10, kind=control.AGENTS[0]), actor(11, 10, kind='vmusr')
        with (patch.object(control, 'send') as send, patch.object(control, 'wait_paused'),
             patch.object(control, 'processes', return_value=[agent, worker]), patch.object(control, 'wait_stopped', return_value=True),
             patch.object(control, 'recover_mount') as recover):
            control.stop_workers([agent, worker], reset=False)
            recover.assert_not_called()
            self.assertIn((agent, signal.SIGTERM), [call.args for call in send.call_args_list])
            self.assertIn((agent, signal.SIGCONT), [call.args for call in send.call_args_list])

    def test_inventory_is_refreshed_only_after_supervisor_has_paused(self):
        agent = actor(10, kind=control.AGENTS[0])
        late_worker = actor(12, 10, kind='vmusr')
        order = []
        with (patch.object(control, 'send') as send,
              patch.object(control, 'wait_paused', side_effect=lambda _: order.append('paused')),
              patch.object(control, 'processes', side_effect=lambda: order.append('inventory') or [agent, late_worker]),
              patch.object(control, 'wait_stopped', return_value=True)):
            control.stop_workers([agent], reset=False)
        self.assertEqual(order, ['paused', 'inventory'])
        self.assertIn((late_worker, signal.SIGTERM), [call.args for call in send.call_args_list])

    def test_pause_timeout_resumes_supervisor_without_aborting_mount(self):
        agent = actor(10, kind=control.AGENTS[0])
        with (patch.object(control, 'send') as send,
              patch.object(control, 'wait_paused', side_effect=RuntimeError('did not pause')),
              patch.object(control, 'recover_mount') as recover):
            with self.assertRaisesRegex(RuntimeError, 'did not pause'):
                control.stop_workers([agent], reset=True)
        self.assertEqual(send.call_args_list[-1].args, (agent, signal.SIGCONT))
        recover.assert_not_called()

    def test_state_record_rejects_symlink_and_wrong_permissions(self):
        if os.geteuid() != 0:
            self.skipTest('disposable root fixture')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / 'state.json'
            control.save(target, {'fixture': True})
            self.assertEqual(control.load(target), {'fixture': True})
            link = root / 'link'
            link.symlink_to(target)
            with self.assertRaises(OSError): control.load(link)
            target.chmod(0o644)
            with self.assertRaises(RuntimeError): control.load(target)

    def test_context_from_another_boot_or_session_never_launches(self):
        with patch.object(control.subprocess, 'Popen') as launch:
            with self.assertRaisesRegex(RuntimeError, 'different login'):
                control.launch({'schema': 1, 'uid': 1000, 'session': 'old', 'cgroup': CGROUP, 'boot': 'old'},
                               1000, '1', CGROUP)
            launch.assert_not_called()

    def test_status_does_not_read_clipboard_or_file_names(self):
        with (patch.object(control, 'processes', return_value=[actor(10, kind='vmusr')]),
             patch.object(control, 'mount_connection', return_value=None)):
            data = control.snapshot()
            self.assertEqual(data['state'], 'running')
            self.assertNotIn('clipboard', {key for key in data if key != 'note'})


if __name__ == '__main__':
    unittest.main()
