# SPDX-License-Identifier: GPL-3.0-or-later
"""Fresh related-unit snapshots preserve ordinary worker lifetime checks."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.networks import NetworkSpec
from karyo_profiles.services import OwnedUnit, ServiceRetained, UnitIdentity


class NativeGroup:
    def __init__(self):
        self.rows, self.lifetimes, self.reads, self.queries = {}, {}, [], []
        self.on_query = self.on_read = lambda: None

    def run(self, *args):
        self.queries.append(args)
        self.on_query()
        assert args[:2] == ("/usr/bin/systemctl", "show")
        names = [name for name in args[2:] if not name.startswith("--")]
        # Native property blocks are bound by Id, independently of order.
        return "\n\n".join(("Id=" + name + "\n" + "".join(
            key + "=" + value + "\n" for key, value in self.rows[name].items())).rstrip("\n")
            for name in reversed(names)) + "\n"

    def exited(self, fd, seconds=0):
        return not self.lifetimes[fd]["alive"]

    def read(self, pid, executable, uid, cgroup, network):
        current = self.lifetimes[pid]
        assert (executable, uid, cgroup, network) == current["identity"]
        self.reads.append(pid)
        self.on_read()
        return current["start"]


class GroupServicesTest(unittest.TestCase):
    def setUp(self):
        self.kernel = NativeGroup()
        self.store = SimpleNamespace(_locked=True)
        spec = NetworkSpec(1002, "ab" * 16)
        self.units = []
        for offset, (role, uid) in enumerate(
                (("dns-bus", 0), ("dns-resolver", 990), ("network-manager", 0))):
            unit = OwnedUnit(self.store, spec, role, uid, self.kernel,
                             process=self.kernel, host_guard=lambda: None,
                             network=None if role == "dns-bus" else (5, 12))
            pid = 900 + offset
            group = "/system.slice/" + unit.name
            unit.identity = UnitIdentity("bc" * 16, pid, group, 456)
            unit.pidfd, unit.executable = pid, (1, 200 + offset)
            self.kernel.rows[unit.name] = dict(
                LoadState="loaded", MainPID=str(pid), InvocationID="bc" * 16,
                ControlGroup=group, Transient="yes", ActiveState="active")
            self.kernel.lifetimes[pid] = {
                "alive": True, "start": 456,
                "identity": (unit.executable, uid, group, unit.network)}
            self.units.append(unit)

    def test_three_live_workers_use_two_fresh_queries_and_all_kernel_identities(self):
        OwnedUnit.verify_many(*self.units)
        self.assertEqual(len(self.kernel.queries), 2)
        self.assertEqual(self.kernel.reads, [900, 901, 902, 900, 901, 902])
        for query in self.kernel.queries:
            self.assertIn("--property=Id", query)
            self.assertTrue(all(unit.name in query for unit in self.units))

    def test_resolver_pair_keeps_the_same_two_boundary_protocol(self):
        OwnedUnit.verify_many(*self.units[:2])
        self.assertEqual(len(self.kernel.queries), 2)
        self.assertEqual(self.kernel.reads, [900, 901, 900, 901])

    def test_worker_restart_between_snapshots_retains_the_old_capture(self):
        unit = self.units[1]
        def restart():
            if len(self.kernel.queries) == 2:
                self.kernel.rows[unit.name].update(InvocationID="de" * 16, MainPID="1500")
        self.kernel.on_query = restart
        with self.assertRaises(ServiceRetained):
            OwnedUnit.verify_many(*self.units)

    def test_process_exit_is_seen_even_before_systemd_updates_properties(self):
        def exit_after_read():
            self.kernel.lifetimes[900]["alive"] = False
        self.kernel.on_read = exit_after_read
        with self.assertRaises(ServiceRetained):
            OwnedUnit.verify_many(*self.units)
        self.assertEqual(len(self.kernel.queries), 2)

    def test_next_verification_does_not_reuse_previous_properties(self):
        OwnedUnit.verify_many(*self.units)
        self.kernel.rows[self.units[2].name]["ActiveState"] = "inactive"
        with self.assertRaises(ServiceRetained):
            OwnedUnit.verify_many(*self.units)
        self.assertEqual(len(self.kernel.queries), 3)
