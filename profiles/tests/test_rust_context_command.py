# SPDX-License-Identifier: GPL-3.0-or-later
"""The command karyo-workspace-context with the accounts and metadata of this system.

The tests need KARYO_RUST_CONTEXT, the path of the built or installed command, and are skipped
without the variable. They change nothing. Root also presents ordinary accounts.
"""
from functools import partial
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.storage import ConfigStore
from test_rust_context import program, reference
from fixture_capabilities import CAP_SETUID, has_capability

COMMAND = program("KARYO_RUST_CONTEXT")
UNAVAILABLE = b"Workspace presentation is unavailable\n"


def run(*arguments, stdout=subprocess.PIPE, **options):
    """The exit status, output and errors of the command."""
    result = subprocess.run([COMMAND, *arguments], stdin=subprocess.DEVNULL, stdout=stdout,
                            stderr=subprocess.PIPE, timeout=30, check=False, **options)
    return result.returncode, result.stdout, result.stderr


def expected(uid):
    """The arguments for both formats, each with what `run` has to return for a user ID."""
    lines = reference(ConfigStore(), LocalAccounts(), uid)
    results = [(0, f"{line}\n".encode(), b"") if line else (1, b"", UNAVAILABLE) for line in lines]
    return list(zip(([], ["--prompt"]), results))


@unittest.skipUnless(COMMAND, "KARYO_RUST_CONTEXT is not set")
class CommandTest(unittest.TestCase):
    def test_formats(self):
        for arguments, result in expected(os.getuid()):
            with self.subTest(arguments=arguments):
                self.assertEqual(run(*arguments), result)

    def test_other_arguments(self):
        for arguments in (["--help"], ["--prompt", "--prompt"], ["--prompt", ""], [""],
                          ["--prompt="], [b"--prompt\xff"]):
            with self.subTest(arguments=arguments):
                self.assertEqual(run(*arguments), (2, b"", b""))

    def test_environment(self):
        forged = dict.fromkeys(("USER", "LOGNAME", "HOME", "SUDO_USER", "SUDO_UID"), "0")
        environments = ({}, {"LC_ALL": "C"}, {"LC_ALL": "POSIX"}, {"LC_ALL": "C.UTF-8"}, forged)
        for arguments, result in expected(os.getuid()):
            for environment in environments:
                with self.subTest(arguments=arguments, environment=environment):
                    self.assertEqual(run(*arguments, env=environment), result)

    def test_closed_output(self):
        for arguments, (status, _, errors) in expected(os.getuid()):
            with self.subTest(arguments=arguments):
                result = run(*arguments, stdout=subprocess.DEVNULL, preexec_fn=partial(os.close, 1))
                self.assertEqual(result, (status, None, errors))

    def test_full_output_is_a_failure(self):
        for arguments in ([], ["--prompt"]):
            with self.subTest(arguments=arguments), open("/dev/full", "wb") as full:
                self.assertEqual(run(*arguments, stdout=full), (1, None, UNAVAILABLE))

    @unittest.skipUnless(os.geteuid() == 0, "changes the real user ID")
    def test_the_real_user_id_selects_the_account(self):
        if not has_capability(CAP_SETUID):
            self.skipTest("the fixture requires CAP_SETUID")
        accounts = [entry for entry in pwd.getpwall() if 1000 <= entry.pw_uid < 65534]
        if not accounts:
            self.skipTest("this system has no ordinary account")
        for entry in accounts[:10]:
            # The effective user stays root, which alone may be able to reach the command.
            identity = partial(os.setresuid, entry.pw_uid, 0, 0)
            for arguments, result in expected(entry.pw_uid):
                with self.subTest(uid=entry.pw_uid, arguments=arguments):
                    status, output, errors = run(*arguments, preexec_fn=identity)
                    self.assertEqual((status, output, errors), result)
                    if status == 0 and not arguments:
                        self.assertEqual(json.loads(output)["workspace"], entry.pw_name)


if __name__ == "__main__":
    unittest.main()
