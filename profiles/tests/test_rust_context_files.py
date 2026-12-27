# SPDX-License-Identifier: GPL-3.0-or-later
"""Which files karyo-workspace-context trusts, compared with the Python metadata helpers.

Only root can prepare these files. They are below /root, because every parent directory has to be
trusted as well. KARYO_RUST_CONTEXT_FIXTURE is explained in test_rust_context.py.
"""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.management import WorkspaceNames
from karyo_profiles.model import Ownership
from karyo_profiles.storage import ConfigStore
from test_rust_context import FIXTURE, fixture, reference
from fixture_capabilities import change_owner

ACCOUNTS = """main:x:1000:1000::/home/main:/bin/bash
work:x:1001:1001:Work:/home/work:/bin/bash
other:x:2000:2000::/home/other:/bin/bash
"""


def replace(create):
    """A change that moves a file or directory away and creates something else in its place."""
    def change(path):
        path.rename(path.with_name("moved"))
        create(path)
    return change


UNTRUSTED = {
    "group-writable": lambda path: path.chmod(0o775),
    "world-writable": lambda path: path.chmod(0o757),
    "foreign": lambda path: change_owner(path, 1, -1),
    "link": replace(lambda path: path.symlink_to("moved")),
    "dangling link": replace(lambda path: path.symlink_to("missing")),
    "FIFO": replace(os.mkfifo),
}
UNUSABLE_FILE = {
    **UNTRUSTED,
    "directory": replace(Path.mkdir),
    "malformed": lambda path: path.write_text("{"),
    "no UTF-8": lambda path: path.write_bytes(path.read_bytes() + b"\xff"),
}
UNUSABLE_DIRECTORY = {**UNTRUSTED, "file": replace(Path.touch)}


@unittest.skipUnless(os.geteuid() == 0, "root-owned metadata files")
@unittest.skipUnless(FIXTURE, "KARYO_RUST_CONTEXT_FIXTURE is not set")
class FilesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir="/root")
        self.addCleanup(temporary.cleanup)
        self.temporary = temporary.name
        self.new_directories()

    def new_directories(self):
        """Starts again with an account database and without any configuration."""
        root = Path(tempfile.mkdtemp(dir=self.temporary))
        self.accounts, self.current, self.legacy = root / "passwd", root / "new", root / "old"
        self.write(self.accounts, ACCOUNTS)

    def write(self, path, content):
        """Installs a file that everybody can read and only root can write, whatever the umask."""
        path.parent.mkdir(mode=0o755, exist_ok=True)
        path.write_bytes(content.encode())
        path.chmod(0o644)

    def prompt(self):
        """The prompt line for the account work, after the library agreed with the reference."""
        paths = [str(path) for path in (self.accounts, self.current, self.legacy)]
        expected = reference(ConfigStore(*paths[1:]), LocalAccounts(paths[0]), 1001)
        self.assertEqual(fixture("files", *paths, "1001"), expected)
        return expected[1]

    def test_every_file_falls_back_on_its_own(self):
        self.assertEqual(self.prompt(), "work\tHome")
        self.write(self.legacy / "desktops.conf", "main work\n")
        self.assertEqual(self.prompt(), "main\tWork")
        self.write(self.legacy / "workspace-names.json", '{"work": "Old"}')
        self.assertEqual(self.prompt(), "main\tOld")
        self.write(self.current / "desktops.conf", "other work\n")
        self.assertEqual(self.prompt(), "other\tOld")
        self.write(self.current / "workspace-names.json", "{}")
        self.assertEqual(self.prompt(), "other\tWork")
        self.write(self.current / "desktops.conf", "")
        self.assertEqual(self.prompt(), "work\tHome")

    def test_the_command_reads_what_the_profile_tools_write(self):
        store = ConfigStore(self.current, self.legacy, self.current.with_name("run"))
        with store.locked():
            store.save_ownership(Ownership.parse("main work\nother\n"))
        self.assertEqual(self.prompt(), "main\tWork")
        for name in ("Research & development", "Лаборатория \"🧪\""):
            WorkspaceNames(store, LocalAccounts(self.accounts)).rename(1000, "work", name)
            self.assertEqual(self.prompt(), f"main\t{name}")

    def refuse(self, select, changes):
        """Every change of the selected path has to end the presentation. Falling back to the
        valid legacy files, or to the defaults, would show an owner."""
        for description, change in changes.items():
            self.new_directories()
            for directory in (self.legacy, self.current):
                self.write(directory / "desktops.conf", "main work\n")
                self.write(directory / "workspace-names.json", '{"work": "Lab"}')
            path = select()
            with self.subTest(path=path.name, state=description):
                self.assertEqual(self.prompt(), "main\tLab")
                change(path)
                if description == "foreign":
                    self.addCleanup(os.chown, path, os.geteuid(), -1)
                self.assertEqual(self.prompt(), "")

    def test_unusable_ownership(self):
        self.refuse(lambda: self.current / "desktops.conf", UNUSABLE_FILE)

    def test_unusable_display_names(self):
        self.refuse(lambda: self.current / "workspace-names.json", UNUSABLE_FILE)

    def test_unusable_configuration_directory(self):
        self.refuse(lambda: self.current, UNUSABLE_DIRECTORY)
        # A directory above both of them is no better.
        writable = {"group-writable": UNTRUSTED["group-writable"], "foreign": UNTRUSTED["foreign"]}
        self.refuse(lambda: self.current.parent, writable)

    def test_unusable_accounts(self):
        changes = {**UNUSABLE_FILE, "missing": Path.unlink}
        # An unusual record is no error by itself.
        changes["malformed"] = lambda path: path.write_text(ACCOUNTS + "work\n")
        self.refuse(lambda: self.accounts, changes)

    def test_size_limits(self):
        # The filler is a comment, white space or a series of records without meaning.
        records = ("#" * 8191 + "\n") * 512
        for path, content, limit in (
                (self.current / "desktops.conf", "main work\n" + "#" * 64 * 1024, 64 * 1024),
                (self.current / "workspace-names.json", "{}" + " " * 64 * 1024, 64 * 1024),
                (self.accounts, ACCOUNTS + records[len(ACCOUNTS):] + "#", 4 * 1024 * 1024)):
            with self.subTest(path=path.name):
                self.write(path, content[:limit])
                self.assertEqual(self.prompt(), "main\tWork")
                self.write(path, content[:limit + 1])
                self.assertEqual(self.prompt(), "")
                self.write(path, content[:limit])


if __name__ == "__main__":
    unittest.main()
