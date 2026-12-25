# SPDX-License-Identifier: GPL-3.0-or-later
"""The installed command: the Rust broker for --serve, otherwise the Python client.

These tests use stand-ins for Cargo and the broker, so they need no Rust.
"""
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

from cargo_fixture import PROFILES, CargoCase

LIBEXEC = '@CMAKE_INSTALL_FULL_LIBEXECDIR@'
# Reports how it was started instead of serving anything.
BROKER = '''#!/usr/bin/python3 -I
import json, os, sys
print(json.dumps({'broker': sys.argv[1:], 'pid': os.getpid(), 'listen': os.environ.get('LISTEN_PID'),
                  'descriptor': os.path.realpath('/proc/self/fd/3')}))
'''
CLIENT = '''import json, sys
def main():
    print(json.dumps({'client': sys.argv[1:]}))
    return 0
'''


class RoutingTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        package = self.root / 'karyo/profiles/karyo_profiles'
        package.mkdir(parents=True)
        (package / '__init__.py').touch()
        (package / 'clipboard_client.py').write_text(CLIENT)
        self.broker = self.program(self.root / 'karyo/profile-clipboard-broker', BROKER)
        template = (PROFILES / 'rust/clipboard/entrypoint.in').read_text(encoding='utf-8')
        self.entry = self.program(self.root / 'karyo-profile-clipboard', template.replace(LIBEXEC, str(self.root)))

    @staticmethod
    def program(path, content):
        path.write_text(content, encoding='utf-8')
        path.chmod(0o755)
        return path

    def run_entry(self, *arguments):
        return subprocess.run([self.entry, *arguments], capture_output=True, text=True, timeout=10)

    def test_serve_becomes_the_broker_in_the_same_process(self):
        # systemd binds LISTEN_PID to the process that it started. A shell stands
        # in for it: it opens descriptor 3 and then becomes the entry.
        script = 'exec 3</dev/null; LISTEN_PID=$$; export LISTEN_PID; exec "$0" --serve'
        result = subprocess.run(['/bin/sh', '-c', script, self.entry], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['broker'], ['--serve'])
        self.assertEqual(report['listen'], str(report['pid']))
        self.assertEqual(report['descriptor'], '/dev/null')

    def test_an_unusable_broker_stops_the_service_visibly(self):
        def damage():
            self.broker.chmod(0o644)
            yield 'not executable'
            self.broker.write_bytes(b'\x7fELF')
            self.broker.chmod(0o755)
            yield 'incomplete'
            self.broker.unlink()
            yield 'missing'
        for state in damage():
            with self.subTest(broker=state):
                result = self.run_entry('--serve')
                self.assertEqual((result.returncode, result.stdout), (1, ''))
                self.assertIn('karyo-profile-clipboard: the broker cannot start:', result.stderr)
                self.assertNotIn('Traceback', result.stderr)

    def test_every_other_command_reaches_only_the_client(self):
        self.broker.unlink()
        for arguments in ([], ['--notify'], ['--serve', 'extra'], ['--unknown']):
            result = self.run_entry(*arguments)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {'client': arguments})
        # wl-paste runs the entry through the interpreter, not as a program.
        result = subprocess.run([sys.executable, '-I', self.entry, '--notify'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(json.loads(result.stdout), {'client': ['--notify']})


class InstallationTest(CargoCase):
    """How CMake builds and installs the component around the broker."""
    CRATE, PACKAGE = 'clipboard', 'profile-clipboard-broker'
    TARGET, COMPONENT = 'karyo-profile-clipboard-broker', 'profile-clipboard-runtime'
    PROGRAMS = {'bin/karyo-profile-clipboard', 'libexec/karyo/profile-clipboard-broker'}
    FILES = {
        'lib/systemd/system/karyo-profile-clipboard.service', 'lib/systemd/system/karyo-profile-clipboard.socket',
        'libexec/karyo/profiles/karyo_profiles/clipboard.py',
        'libexec/karyo/profiles/karyo_profiles/clipboard_client.py',
        'share/doc/karyo-profile-clipboard/LICENSE', 'share/doc/karyo-profile-clipboard/README.md',
        'share/doc/karyo-profile-clipboard/RUST_BROKER.md'}

    def served(self):
        """The sources of the broker that the installed service command becomes."""
        return self.run_installed('bin/karyo-profile-clipboard', '--serve')

    def test_both_projects_install_the_client_with_the_rust_broker(self):
        before = self.snapshot()
        for project in ('.', 'profiles'):  # The complete checkout and the standalone project.
            with self.subTest(project=project):
                self.use_project(project)
                self.configure()
                self.cmake('--build', self.build)
                installed = self.install()
                self.assertEqual({name: stat.S_IMODE(path.stat().st_mode) for name, path in installed.items()},
                                 {**dict.fromkeys(self.PROGRAMS, 0o755), **dict.fromkeys(self.FILES, 0o644)})
                unit = installed['lib/systemd/system/karyo-profile-clipboard.service'].read_text(encoding='utf-8')
                self.assertIn(f'\nExecStart={self.prefix}/bin/karyo-profile-clipboard --serve\n', unit)
                self.assertEqual(self.served(), self.inputs())
                self.assertEqual(self.snapshot(), before)

    def test_every_changed_input_replaces_the_whole_copy_once(self):
        library, tests = self.crate / 'src', self.crate / 'tests'
        edits = {
            'change': lambda: (library / 'wire.rs').write_text('// changed\n'),
            'addition': lambda: (library / 'added.rs').write_text('// added\n'),
            # Nothing is newer than the copy from here on; only the names differ.
            'move': lambda: (library / 'added.rs').rename(tests / 'moved.rs'),
            'removal': lambda: (tests / 'moved.rs').unlink()}
        self.configure()
        self.compile()
        for resolutions, (name, edit) in enumerate(edits.items(), 2):
            with self.subTest(edit=name):
                with self.editing():
                    edit()
                before = self.snapshot()
                self.compile()
                self.install()
                self.assertEqual(self.served(), self.inputs())
                self.compile()  # Nothing changed since then.
                self.assertEqual(self.calls('generate-lockfile'), resolutions)
                self.assertEqual(self.snapshot(), before)

        # An upgrade can replace the crates without changing any input.
        self.compile('--clean-first')
        self.assertEqual(self.calls('generate-lockfile'), len(edits) + 2)
        self.use_home('other-cargo-home')
        self.configure(f'-DKARYO_CARGO_HOME={self.cargo_home}')
        self.compile()
        self.assertEqual(self.calls('generate-lockfile'), 1)

    def test_failures_are_visible_and_install_no_broker(self):
        self.assertIn('KARYO_CARGO_HOME', self.configure(CARGO_HOME='', fails=True))
        self.configure()  # The cache does not keep the missing value of that first attempt.
        for command in ('generate-lockfile', 'build'):
            with self.subTest(failure=command), self.failing(command):
                self.compile(fails=True)
                self.assertNotIn('libexec/karyo/profile-clipboard-broker', self.install(fails=True))
        self.compile()
        self.install()
        self.assertEqual(self.served(), self.inputs())

        # After a failed configuration, the previous one can still be installed.
        self.configure('-DKARYO_CARGO_HOME=/nonexistent', fails=True)
        self.install()
        self.assertEqual(self.served(), self.inputs())


if __name__ == '__main__':
    unittest.main()
