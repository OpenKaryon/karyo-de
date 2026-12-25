# SPDX-License-Identifier: GPL-3.0-or-later
"""The installed karyo-workspace-context --prompt for the users of a made-up system.

The test needs KARYO_RUST_CONTEXT_INSTALLED, the path of the installed command, and is skipped
without the variable. The root directory of the made-up system holds only its metadata, the command
and the read-only /usr of this system. New namespaces keep the network, other processes and all
other files away. Root can create them, and so can an ordinary user with subordinate IDs. An
isolation that is not possible is a failure.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve()
INSTALLED = os.environ.get("KARYO_RUST_CONTEXT_INSTALLED")

METADATA = {
    "etc/passwd": """root:x:0:0:root:/root:/bin/bash
main:x:61001:61001:Main:/home/main:/bin/bash
work:x:61002:61002:Work:/home/work:/bin/bash
lab:x:61003:61003:Лаборатория,,,:/home/lab:/bin/bash
solo:x:61004:61004:Solo:/home/solo:/bin/bash
""",
    "etc/karyo/desktops.conf": "main work lab\n",
    "etc/karyo/workspace-names.json": '{"work": "R & D"}\n',
}

# The exit status, output and errors for every user ID. The last one has no account.
EXPECTED = {
    61001: (0, "main\tHome\n", ""),
    61002: (0, "main\tR & D\n", ""),
    61003: (0, "main\tЛаборатория\n", ""),
    61004: (0, "solo\tHome\n", ""),
    61005: (1, "", "Workspace presentation is unavailable\n"),
}


def enter_system(root, installed):
    """Creates the system in a directory and makes it the root directory of this process."""
    os.umask(0o022)
    subprocess.run(["mount", "-t", "tmpfs", "-o", "mode=0755", "tmpfs", root], check=True)
    (root / "usr").mkdir()
    subprocess.run(["mount", "-o", "rbind,ro", "/usr", root / "usr"], check=True)
    for link in map(Path, ("/bin", "/lib", "/lib32", "/lib64", "/libx32", "/sbin")):
        if link.is_symlink():
            (root / link.name).symlink_to(os.readlink(link))
    for name, content in METADATA.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content, encoding="utf-8")
    shutil.copyfile(installed, root / "command")
    (root / "command").chmod(0o755)
    os.chroot(root)
    os.chdir("/")


def check_prompts():
    for uid, expected in EXPECTED.items():
        # Nothing else is open. Without /proc, close_fds might try every possible number.
        result = subprocess.run(["/command", "--prompt"], user=uid, group=uid, extra_groups=[],
                                env={}, capture_output=True, close_fds=False, timeout=30,
                                check=False)
        actual = (result.returncode, result.stdout.decode(), result.stderr.decode())
        if actual != expected:
            sys.exit(f"User {uid}: {actual} instead of {expected}")


@unittest.skipUnless(INSTALLED, "KARYO_RUST_CONTEXT_INSTALLED is not set")
class InstalledTest(unittest.TestCase):
    def test_the_prompt_of_every_user(self):
        with open(INSTALLED, "rb") as installed:
            # A system that was not upgraded can still have the former script.
            self.assertEqual(installed.read(4), b"\x7fELF", "this is not the Rust command")
        namespaces = ["--mount", "--net", "--pid", "--kill-child"]
        if os.geteuid() != 0:
            namespaces += ["--map-root-user", "--map-auto"]
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(["unshare", *namespaces, sys.executable, "-I", "-B", SCRIPT,
                                     "--isolated", root, os.path.abspath(INSTALLED)],
                                    env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, encoding="utf-8", timeout=120,
                                    check=False)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--isolated"]:
        enter_system(Path(sys.argv[2]), sys.argv[3])
        check_prompts()
    else:
        unittest.main()
