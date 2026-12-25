# SPDX-License-Identifier: GPL-3.0-or-later
"""karyo-workspace-context on the text of its files, compared with the Python metadata helpers.

All other profile tools use these helpers, so a file has to mean the same to them and to the
command. The tests of this reference always run. The Rust library needs KARYO_RUST_CONTEXT_FIXTURE,
the path of its built example context_fixture. Without the variable its tests are skipped, and a
path that is no program is an error.
"""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unicodedata
import unittest
from unittest.mock import patch

PROFILES = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROFILES))
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.model import label
from karyo_profiles.storage import ConfigStore


def program(variable):
    """The absolute path of the program that a variable names, None without the variable."""
    path = os.environ.get(variable)
    if path is None:
        return None
    if not os.path.isfile(path) or not os.access(path, os.X_OK):
        raise RuntimeError(f"{variable} is not the path of a program: {path!r}")
    return os.path.abspath(path)


FIXTURE = program("KARYO_RUST_CONTEXT_FIXTURE")


def fixture(*arguments, cases=()):
    """The lines that context_fixture prints, with one JSON object per case as its input."""
    text = "".join(json.dumps(case) + "\n" for case in cases)
    result = subprocess.run([FIXTURE, *arguments], input=text.encode(), stdout=subprocess.PIPE,
                            timeout=60, check=True)
    return result.stdout.decode().split("\n")[:-1]


def reference(store, accounts, uid):
    """The JSON line and the prompt line for a user ID, both empty without a presentation."""
    try:
        account = accounts.by_uid(uid)
        owner = accounts.account(store.ownership().owner(account.name)).name
        default = "Home" if account.name == owner else accounts.caption(account.name)
        shown = store.workspace_name(account.name, default)
    except (OSError, ValueError, RuntimeError):
        return ["", ""]
    document = {"owner": owner, "workspace": account.name, "label": shown, "home": account.home}
    return [json.dumps(document), f"{owner}\t{shown}"]


class TextStore(ConfigStore):
    """A configuration from text. Files that are left out are missing."""

    def __init__(self, files):
        super().__init__()
        self.files = files

    def _read(self, relative, *, missing=""):
        return self.files.get(str(relative), missing)


def reference_on_text(case):
    """The lines of the reference for a case. It reads the account database from a temporary file
    that looks as if root had installed it."""
    members = {"desktops.conf": "ownership", "workspace-names.json": "names"}
    store = TextStore({name: case[member] for name, member in members.items() if member in case})

    def installed(descriptor, fstat=os.fstat):
        status = fstat(descriptor)
        return SimpleNamespace(st_mode=status.st_mode & ~0o022, st_uid=0, st_size=status.st_size)

    with tempfile.NamedTemporaryFile() as database:
        database.write(case["accounts"].encode())
        database.flush()
        with patch.object(os, "fstat", installed):
            return reference(store, LocalAccounts(database.name), int(case["uid"]))


def shared_cases():
    """The cases of the Rust tests, completed with their default accounts."""
    path = PROFILES / "rust/context/tests/presentation.jsonl"
    defaults, *cases = map(json.loads, path.read_text(encoding="utf-8").splitlines())
    return [{"accounts": defaults["accounts"], **case} for case in cases]


def limits():
    """Cases at the limits of the file formats: a description, the validity and the case."""
    work = "work:x:1001:1001::/home/work:/bin/sh\n"
    zeros = "0" * 4300
    replaced = '{"work": %s, "work": "Lab"}'
    names = [json.dumps({f"a{number}": "x" for number in range(count)}) for count in (1024, 1025)]
    rows = (
        ("8192 bytes in a record", True, {"accounts": work + "a" * 8191 + "\n"}),
        ("8193 bytes in a record", False, {"accounts": work + "a" * 8192 + "\n"}),
        ("8192 bytes in the last record", True, {"accounts": work + "a" * 8192}),
        ("8193 bytes in 4097 characters", False, {"accounts": work + "é" * 4096 + "\n"}),
        ("4300 digits in a user ID", True, {"accounts": f"{work}a:x:{zeros}::::\n"}),
        ("4301 digits in a user ID", False, {"accounts": f"{work}a:x:{zeros}1::::\n"}),
        ("4301 digits in an incomplete record", True, {"accounts": f"{work}a:x:{zeros}1\n"}),
        ("4300 digits in a group ID", True, {"accounts": work.replace(":1001::", f":{zeros}::")}),
        ("4301 digits in a group ID", False, {"accounts": work.replace(":1001::", f":{zeros}0::")}),
        ("4300 digits in a JSON integer", True, {"names": replaced % f"-1{zeros[1:]}"}),
        ("4301 digits in a JSON integer", False, {"names": replaced % f"-1{zeros}"}),
        ("4301 digits in a JSON float", True, {"names": replaced % f"-1{zeros}.0"}),
        ("200 nested JSON lists", True, {"names": replaced % ("[" * 200 + "]" * 200)}),
        ("1024 display names", True, {"names": names[0]}),
        ("1025 display names", False, {"names": names[1]}),
        ("80 wide characters in a name", True, {"names": json.dumps({"work": "🧪" * 80})}),
        ("81 wide characters in a name", False, {"names": json.dumps({"work": "🧪" * 81})}),
    )
    return [(description, valid, {"uid": "1001", "accounts": work, **files})
            for description, valid, files in rows]


def mutations(count):
    """Reproducible cases with small changes in the files of valid shared cases."""
    generator = random.Random(count)
    fragments = ["", *"\0\t\n\r\x1c\x1f\x85\xa0\u2028\ufeff\u200d\u0301é漢🧪\u0661",
                 *" #$+-./019:,aZ\"\\{}[]", "main", "work", '"work": ', '"Lab", ', "NaN", "1e9",
                 "\\n", "\\ud83e", "\\uddea"]
    valid = [case for case in shared_cases() if "prompt" in case]
    for _ in range(count):
        case = dict(generator.choice(valid))
        files = [name for name in ("accounts", "ownership", "names") if name in case]
        for _ in range(generator.randint(1, 3)):
            name = generator.choice(files)
            text = case[name]
            start = generator.randint(0, len(text))
            end = start + generator.choice([0, 0, 1, 3])
            case[name] = text[:start] + generator.choice(fragments) + text[end:]
        yield case


bounded_integers = unittest.skipUnless(hasattr(sys, "get_int_max_str_digits"),
                                       "this Python converts integers of any length")


class ReferenceTest(unittest.TestCase):
    """Keeps the shared expectations true for the reference, even without a Rust toolchain."""

    def test_shared_cases(self):
        for case in shared_cases():
            with self.subTest(case["case"]):
                document, prompt = reference_on_text(case)
                self.assertEqual(prompt, case.get("prompt", ""))
                self.assertEqual(bool(document), bool(prompt))
                self.assertEqual(document, case.get("json", document))

    @bounded_integers
    def test_limits(self):
        for description, valid, case in limits():
            with self.subTest(description):
                self.assertEqual(all(reference_on_text(case)), valid)


@unittest.skipUnless(FIXTURE, "KARYO_RUST_CONTEXT_FIXTURE is not set")
class RustTest(unittest.TestCase):
    def compare(self, cases):
        """Requires the lines of the reference from the library and counts the available cases."""
        lines = fixture("text", cases=cases)
        self.assertEqual(len(lines), 2 * len(cases))
        available = 0
        for number, case in enumerate(cases):
            actual = lines[2 * number:2 * number + 2]
            self.assertEqual(actual, reference_on_text(case), case)
            available += all(actual)
        return available

    def test_shared_cases(self):
        cases = shared_cases()
        self.assertEqual(self.compare(cases), sum("prompt" in case for case in cases))

    @bounded_integers
    def test_limits(self):
        rows = limits()
        available = self.compare([case for _, _, case in rows])
        self.assertEqual(available, sum(valid for _, valid, _ in rows))

    def test_mutations(self):
        available = self.compare(list(mutations(2000)))
        # Changes that nearly always or never matter would compare very little.
        self.assertGreater(available, 200)
        self.assertLess(available, 1800)

    @unittest.skipUnless(unicodedata.unidata_version == "15.1.0",
                         "the library has the Unicode version of Python 3.13")
    def test_every_character(self):
        codes = [*range(0xD800), *range(0xE000, sys.maxunicode + 1)]
        characters = [chr(code) for code in codes]

        def visible(character):
            try:
                return bool(label(f"a{character}a"))
            except ValueError:
                return character in ":,"  # Refused by another rule.

        expected = {"visible": filter(visible, characters),
                    "space": filter(str.isspace, characters),
                    "break": [c for c in characters if len(f"a{c}a".splitlines()) == 2]}
        decimals = [c for c in characters if c.isdecimal()]
        for value in range(10):
            expected[f"digit-{value}"] = [c for c in decimals if int(c) == value]
        for line in fixture("characters"):
            name, *members = line.split()
            difference = {chr(int(code, 16)) for code in members} ^ set(expected.pop(name))
            self.assertEqual(sorted(difference)[:20], [], name)
        self.assertEqual(list(expected), [])


if __name__ == "__main__":
    unittest.main()
