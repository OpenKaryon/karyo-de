# SPDX-License-Identifier: GPL-3.0-or-later
"""How CMake builds and installs karyo-workspace-context, with a stand-in for Cargo."""
import os
import stat
import unittest

from cargo_fixture import CargoCase


class BuildTest(CargoCase):
    CRATE, PACKAGE = "context", "karyo-workspace-context"
    TARGET, COMPONENT = "karyo-workspace-context-rust", "profile-accounts-runtime"
    COMMAND = "bin/karyo-workspace-context"

    def assert_current_command(self):
        """The installed command comes from the current contents of the crate and nothing else."""
        self.assertEqual(self.run_installed(self.COMMAND, "--prompt"), self.inputs())

    def test_both_projects_leave_a_read_only_checkout_as_it_is(self):
        before = self.snapshot()
        for project in (".", "profiles"):  # The complete checkout and the standalone project.
            with self.subTest(project=project):
                self.use_project(project)
                self.configure()
                self.cmake("--build", self.build)
                command = self.install()[self.COMMAND]
                self.assertEqual(stat.S_IMODE(command.stat().st_mode), 0o755)
                self.assert_current_command()
                self.assertEqual(self.snapshot(), before)

    def test_a_rebuild_follows_the_source(self):
        self.configure()
        self.compile()
        unchanged = self.build / "context-rust/source/src/lib.rs"
        time = unchanged.stat().st_mtime_ns
        with self.editing():
            changed = self.crate / "src/main.rs"
            changed.write_text("// An older version\n")
            os.utime(changed, (0, 0))
            (self.crate / "tests/files.rs").rename(self.crate / "tests/renamed.rs")
        self.compile()
        self.install()
        self.assert_current_command()
        # With a new time, Cargo would compile the crate again in every build.
        self.assertEqual(unchanged.stat().st_mtime_ns, time)
        # The installed crates can change between builds.
        self.assertEqual(self.calls("generate-lockfile"), 2)

    def test_a_failed_build_leaves_nothing_to_install(self):
        self.configure()
        for command in ("generate-lockfile", "build"):
            with self.subTest(failure=command):
                self.compile()
                with self.failing(command):
                    self.compile(fails=True)
                    self.assertNotIn(self.COMMAND, self.install(fails=True))


if __name__ == "__main__":
    unittest.main()
