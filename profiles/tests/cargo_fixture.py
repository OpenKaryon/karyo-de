# SPDX-License-Identifier: GPL-3.0-or-later
"""The Rust programs of cmake/Profiles.cmake, built with a stand-in for Cargo.

CMake, its generator and the installation are real and work on a private checkout.
They need no Rust toolchain and no crates, and use no setting of the caller.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROFILES = Path(__file__).resolve().parents[1]
# Both generators track changes differently. CMAKE_GENERATOR selects one of them.
GENERATOR = os.environ.get('CMAKE_GENERATOR') or (
    'Ninja' if shutil.which('ninja') else 'Unix Makefiles' if shutil.which('make') else None)
# Includes the component like the complete desktop, which itself needs Qt.
CHECKOUT = '''cmake_minimum_required(VERSION 3.21)
project(Checkout LANGUAGES NONE)
include(GNUInstallDirs)
include(cmake/Profiles.cmake)
'''
# Like Cargo, this needs a configured home, writes the lock file next to the
# manifest and refuses one that is missing or belongs to another manifest. Its
# programs print their arguments and the digests of all files in the crate. The
# home records the commands for each package and can make one of them fail.
CARGO = r'''
import hashlib
import json
import os
from pathlib import Path
import re
import sys

command, *options = sys.argv[1:]
given = dict(zip(options, options[1:]))
manifest, home = Path(given['--manifest-path']), Path(os.environ['CARGO_HOME'])
content = manifest.read_text(encoding='utf-8')
package = re.search('^name = "(.+)"$', content, re.MULTILINE)[1]
with open(home / f'{package}.calls', 'a', encoding='utf-8') as calls:
    print(command, file=calls)
failure = home / f'{package}.failure'
if failure.exists() and failure.read_text(encoding='utf-8') == command:
    sys.exit('This command was told to fail')
if '--offline' not in options or not (home / 'config.toml').is_file():
    sys.exit('The crates of the distribution are not used')

lock = manifest.with_name('Cargo.lock')
if command == 'generate-lockfile':
    lock.write_text(content, encoding='utf-8')
    sys.exit()
if command != 'build' or '--locked' not in options or lock.read_text(encoding='utf-8') != content:
    sys.exit('The lock file is unused or belongs to another manifest')
files = {str(path.relative_to(manifest.parent)): hashlib.sha256(path.read_bytes()).hexdigest()
         for path in manifest.parent.rglob('*') if path.is_file() and path != lock}
target = Path(given.get('--target-dir') or os.environ['CARGO_TARGET_DIR'])
for kind, directory in (('--bin', '.'), ('--example', 'examples')):
    if kind in given:
        program = target / ('release' if '--release' in options else 'debug') / directory / given[kind]
        program.parent.mkdir(parents=True, exist_ok=True)
        program.write_text(f"#!/bin/sh\necho \"$*\"\necho '{json.dumps(files)}'\n", encoding='utf-8')
        program.chmod(0o755)
'''


@unittest.skipUnless(shutil.which('cmake') and GENERATOR, 'CMake with Ninja or Make is unavailable')
class CargoCase(unittest.TestCase):
    """Tests of one crate. The checkout is read-only, except while a test edits it."""
    CRATE = PACKAGE = TARGET = COMPONENT = None

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.prefix, self.checkout = self.root / 'prefix', self.root / 'checkout'
        self.crate = self.checkout / 'profiles/rust' / self.CRATE
        self.cargo = self.root / 'cargo'
        self.cargo.write_text(f'#!{sys.executable} -I\n{CARGO}', encoding='utf-8')
        self.cargo.chmod(0o755)
        self.use_home('cargo-home')

        shutil.copytree(PROFILES, self.checkout / 'profiles', ignore=self.unused)
        shutil.copytree(PROFILES.parent / 'cmake', self.checkout / 'cmake')
        shutil.copyfile(PROFILES.parent / 'LICENSE', self.checkout / 'LICENSE')
        (self.checkout / 'CMakeLists.txt').write_text(CHECKOUT, encoding='utf-8')
        self.addCleanup(self.protect, writable=True)
        self.protect()
        self.use_project('profiles')

    @staticmethod
    def unused(directory, names):
        """Generated files and these Python tests, but not the tests of the crates."""
        return {name for name in names if name in ('__pycache__', 'target', 'Cargo.lock')
                or Path(directory, name) == PROFILES / 'tests'}

    def protect(self, writable=False):
        """Modes do not stop root, so the tests also compare snapshots."""
        for path in (self.checkout, *self.checkout.rglob('*')):
            mode = 0o755 if path.is_dir() else 0o644
            path.chmod(mode if writable else mode & 0o555)

    @contextlib.contextmanager
    def editing(self):
        self.protect(writable=True)
        try:
            yield
        finally:
            self.protect()

    def snapshot(self):
        """Every name in the checkout with the time of its last change of any kind."""
        paths = (self.checkout, *self.checkout.rglob('*'))
        return {str(path.relative_to(self.root)): path.stat().st_ctime_ns for path in paths}

    def use_home(self, name):
        """Select a new Cargo home, which has its own records."""
        self.cargo_home = self.root / name
        self.cargo_home.mkdir()
        (self.cargo_home / 'config.toml').touch()

    def use_project(self, project):
        """Select a project of the checkout, with a build directory of its own."""
        self.source, self.build = self.checkout / project, Path(tempfile.mkdtemp(dir=self.root))

    def calls(self, command):
        """How often Cargo got this command for the package under test."""
        return (self.cargo_home / f'{self.PACKAGE}.calls').read_text(encoding='utf-8').split().count(command)

    @contextlib.contextmanager
    def failing(self, command):
        """Cargo fails at this command, but only for the package under test."""
        failure = self.cargo_home / f'{self.PACKAGE}.failure'
        failure.write_text(command, encoding='utf-8')
        try:
            yield
        finally:
            failure.unlink()

    def cmake(self, *arguments, fails=False, **variables):
        """Run CMake with these environment variables only and return its output."""
        result = subprocess.run(['cmake', *map(str, arguments)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, timeout=60,
                                env={'PATH': os.environ['PATH'], **variables})
        self.assertEqual(result.returncode != 0, fails, result.stdout[-4000:])
        return result.stdout

    def configure(self, *options, **others):
        """Only this step has CARGO_HOME. Later ones must use what it configured."""
        return self.cmake('-S', self.source, '-B', self.build, '-G', GENERATOR, f'-DKARYO_CARGO={self.cargo}',
                          f'-DCMAKE_INSTALL_PREFIX={self.prefix}', *options,
                          **{'CARGO_HOME': str(self.cargo_home), **others})

    def compile(self, *options, **others):
        """Build the program under test without the other one."""
        return self.cmake('--build', self.build, '--target', self.TARGET, *options, **others)

    def install(self, **others):
        """Install the component into an empty prefix and return its files by name."""
        shutil.rmtree(self.prefix, ignore_errors=True)
        self.cmake('--install', self.build, '--component', self.COMPONENT, **others)
        return {str(path.relative_to(self.prefix)): path for path in self.prefix.rglob('*') if path.is_file()}

    def run_installed(self, command, *arguments):
        """The digests of the files from which the program behind this command was built."""
        result = subprocess.run([self.prefix / command, *arguments], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        received, files = result.stdout.splitlines()
        self.assertEqual(received, ' '.join(arguments))
        return json.loads(files)

    def inputs(self):
        """What a complete and clean copy of the crate has to contain."""
        paths = [self.crate / 'Cargo.toml', *self.crate.rglob('*.rs'), *self.crate.rglob('*.jsonl')]
        return {str(path.relative_to(self.crate)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
