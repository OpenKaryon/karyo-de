# SPDX-License-Identifier: GPL-3.0-or-later
"""The Rust broker library against a model and the Python profile tools.

The model answers requests. The profile tools read the same accounts and families
as the broker and have to agree with it. All inputs are synthetic.

KARYO_CLIPBOARD_FIXTURE names the built parity_fixture example. Without it these
tests are skipped. Once it is set, a missing or broken program is a failure.
"""
from contextlib import ExitStack
from dataclasses import astuple
import hashlib
import json
import os
from pathlib import Path
from random import Random
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from fixture_capabilities import change_owner

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from clipboard_fixture import CACHE_FAMILIES, PNG, TEXT, ZERO, Model
from karyo_profiles import clipboard as protocol
from karyo_profiles.clipboard_client import Synchronizer
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.model import Ownership
from karyo_profiles.storage import ConfigStore

FIXTURE = os.environ.get('KARYO_CLIPBOARD_FIXTURE')
HOME, OTHER = ('home', 'work'), ('other', 'child')


class RustBroker:
    """The parity fixture behind a private pipe."""

    def __init__(self):
        self.process = subprocess.Popen([FIXTURE], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def close(self):
        self.process.stdin.close()
        self.process.stdout.close()
        self.process.wait(timeout=5)

    def call(self, operation, *data):
        command = b''.join((operation, *data))
        self.process.stdin.write(struct.pack('!I', len(command)) + command)
        self.process.stdin.flush()
        return self.read(struct.unpack('!I', self.read(4))[0])

    def read(self, size):
        data = self.process.stdout.read(size)
        if len(data) != size:
            raise RuntimeError('The Rust parity fixture ended unexpectedly')
        return data

    def configure(self, epoch, groups):
        rows = ''.join(f'{uid} {" ".join(names)}\n' for uid, names in groups.items())
        if self.call(b'M', f'{epoch}\n{rows}'.encode()) != b'.':
            raise RuntimeError('The Rust parity fixture refused its configuration')

    def exchange(self, uid, frame):
        reply = self.call(b'E', struct.pack('!I', uid), frame)
        return None if reply == b'!' else reply[1:]

    def family(self, operation, uid, *data):
        """Untrusted metadata and an outsider both mean: no shared clipboard."""
        reply = self.call(operation, struct.pack('!I', uid), *data)
        if reply in (b'!', b'-'):
            return None
        return [member.split(':') for member in reply[1:].decode().split('\n')]


def shared_family(accounts, ownership, uid):
    """The members that share with this user, according to the Python profile tools."""
    try:
        names = ownership().family(accounts.by_uid(uid).name)
        members = [[str(field) for field in astuple(accounts.account(name))] for name in names]
    except (OSError, ValueError):
        return None
    return members if len(members) > 1 else None


@unittest.skipUnless(FIXTURE, 'KARYO_CLIPBOARD_FIXTURE does not select a Rust build')
class ParityCase(unittest.TestCase):
    def setUp(self):
        self.rust = RustBroker()
        self.addCleanup(self.rust.close)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)


class PolicyParityTest(ParityCase):
    """Requests with explicit user IDs, without any socket."""

    def setUp(self):
        super().setUp()
        self.epoch, self.model = 1, Model({})
        self.configure({1001: HOME, 1002: HOME, 1003: OTHER, 1004: OTHER})

    def configure(self, groups, *, renewed=False, broken=False):
        """The same members for both. New or unusable metadata drops all selections."""
        self.groups = groups
        self.epoch += int(renewed)
        self.rust.configure('!' if broken else self.epoch, groups)
        self.model.groups = {} if broken else groups
        if renewed or broken:
            self.model.states.clear()

    def exchange(self, uid, frame):
        """One frame for both. The common reply is None for a refusal."""
        expected, actual = self.model.exchange(uid, frame), self.rust.exchange(uid, frame)
        summary = [None if reply is None else (len(reply), reply[:40]) for reply in (expected, actual)]
        self.assertTrue(expected == actual, (uid, frame[:40], summary))
        return expected

    def send(self, uid, operation, value=b'', known=ZERO):
        frame = protocol.request(ord(operation), known, value)
        return protocol.parse_response(self.exchange(uid, frame))

    def test_random_transcripts_have_identical_replies(self):
        random = Random(20260101)
        users = (1001, 1002, 1003, 1004, 1000, 0, 65534)
        layouts = (dict(self.groups), {1003: OTHER, 1004: OTHER}, {},
                   {uid: HOME + ('child',) for uid in (1001, 1002, 1004)})
        values = (TEXT, PNG, b'text/plain;charset=utf-8\0', b'image/png\0', b'image/png\0\0\xff\0')
        malformed = (b'', b'\1', b'\1G' + ZERO[1:], b'\2G' + ZERO, b'\1X' + ZERO, b'\1g' + ZERO,
                     b'\1G' + ZERO + b'x', b'\1C' + ZERO + b'\0', b'\1U' + ZERO, b'\1S' + ZERO + b'image/png',
                     b'\1U' + ZERO + b'text/html\0x', b'\1U' + ZERO + b'\0image/png\0')
        revisions, kinds = [ZERO], set()
        for unused in range(4000):
            event = random.random()
            if event < .03:
                # The valid request below makes the broker notice this at once.
                self.configure(random.choice(layouts), renewed=random.random() < .5, broken=random.random() < .2)
            if event > .95:
                frame = random.choice(malformed)
            else:
                operation = random.choice('GGGUSC')
                value = random.choice(values) if operation in 'US' else b''
                frame = protocol.request(ord(operation), random.choice(revisions[-6:]), value)
            reply = self.exchange(random.choice(users), frame)
            kinds.add(reply and reply[1:2])
            if reply:
                revisions.append(reply[2:34])
        self.assertEqual(kinds, {None, b'D', b'C', b'N', b'E', b'Z'})

    def test_family_and_size_limits_evict_the_same_entries(self):
        users = range(2000, 2000 + CACHE_FAMILIES + 1)
        self.configure({uid: (f'user{uid}', 'shared') for uid in users})
        for uid in users[:-1]:
            self.send(uid, 'U', TEXT)
        self.send(users[0], 'G')
        self.send(users[-1], 'U', PNG)
        kept = [uid for uid in users if self.send(uid, 'G')[0] == b'D']
        self.assertEqual(kept, [uid for uid in users if uid != users[1]])

        largest = b'image/png\0' + b'\7' * protocol.LIMIT
        for uid in users[:4]:
            self.assertEqual(self.send(uid, 'U', largest)[0], b'D')
        kept = [uid for uid in users if self.send(uid, 'G')[0] == b'D']
        self.assertEqual(kept, list(users[1:4]))

    def test_the_content_limit_is_exact_for_both_types(self):
        for mime in protocol.TYPES:
            for size, accepted in ((protocol.LIMIT, True), (protocol.LIMIT + 1, False)):
                reply = self.exchange(1001, b'\1U' + ZERO + mime + b'\0' + bytes(size))
                self.assertEqual(reply is not None, accepted)

    def test_the_client_state_machine_converges(self):
        def cycle(uid, state, current, changed=True, clear=False):
            reply = self.exchange(uid, state.message(current, False, changed, clear))
            return state.accept(reply, current, False, writes.append)
        home, work, writes = Synchronizer(), Synchronizer(), []
        self.assertEqual(cycle(1001, home, TEXT), TEXT)
        self.assertEqual(cycle(1002, work, PNG), TEXT)     # A startup seed never wins.
        self.assertEqual(cycle(1002, work, PNG), PNG)      # A genuine copy does.
        self.assertEqual(cycle(1001, home, TEXT, changed=False), PNG)
        self.assertIsNone(cycle(1001, home, PNG, clear=True))
        self.assertIsNone(cycle(1002, work, PNG, changed=False))
        self.assertEqual(writes, [TEXT, PNG, b'', b''])
        self.configure(self.groups, renewed=True)          # Invalidation, then a new copy.
        self.assertEqual(cycle(1002, work, PNG), PNG)
        self.assertEqual(cycle(1001, home, None, changed=False), PNG)


class MetadataParityTest(ParityCase):
    """Ownership and account rules on contents, without root-owned files."""
    ACCOUNTS = {
        'home': 'home:x:1001:1001:Home:/home/home:/bin/sh', 'work': 'work:x:1002:1002:Work:/home/work:/bin/sh',
        'other': 'other:x:1003:1003::/home/other:/bin/sh', 'child': 'child:x:1004:1004::/home/child:/bin/sh'}
    USERS = (0, 999, 1001, 1002, 1003, 1004, 1005, 65534, 2**32 - 1)

    def test_shared_ownership_corpus_and_random_configurations(self):
        corpus = json.loads(Path(__file__).with_name('policy-corpus.json').read_text(encoding='utf-8'))
        texts = [case['text'] for case in corpus['ownership']]
        self.assertTrue(texts)
        random = Random(20260102)
        tokens = ('a', 'b', 'work', '_x', 'm$', '$', '-', '.', '1', 'ы', '#', '\0', ' ', ' ', '\t', '\n', '\n', '\r',
                  '\v', '\f', '\x1c', '\x1d', '\x1e', '\x1f', '\x85', '\xa0', '\u180e', '\u200b', '\u2028', '\u2029',
                  '\u202f', '\u3000', '\ufeff')
        texts += [''.join(random.choices(tokens, k=random.randrange(12))) for unused in range(3000)]
        texts += ['#' * 65536, '#' * 65537]
        for text in texts:
            try:
                expected = '=' + Ownership.parse(text).serialize()
            except ValueError:
                expected = '!'
            self.assertEqual(self.rust.call(b'O', text.encode()).decode(), expected, repr(text[:80]))

    def compare(self, passwd, ownership):
        database = self.directory / 'passwd'
        database.write_bytes(passwd)
        database.chmod(0o600)
        accounts, native = LocalAccounts(database), os.fstat

        def root_fstat(descriptor):
            info = native(descriptor)
            return os.stat_result((*info[:4], 0, 0, *info[6:10]))

        with patch.object(os, 'fstat', root_fstat):
            found = {uid: shared_family(accounts, lambda: Ownership.parse(ownership), uid) for uid in self.USERS}
        for uid, expected in found.items():
            actual = self.rust.family(b'F', uid, struct.pack('!I', len(passwd)), passwd, ownership.encode())
            self.assertEqual(actual, expected, (uid, passwd[-300:]))
        return found

    def test_account_records_decide_identically(self):
        def replaced(**records):
            return ('\n'.join({**self.ACCOUNTS, **records}.values()) + '\n').encode()
        ownership = 'home work\nother child\n'
        ordinary = replaced()
        found = self.compare(ordinary, ownership)
        self.assertEqual(found[1001], [self.fields('home'), self.fields('work')])
        self.assertEqual((found[1001], found[1003]), (found[1002], found[1004]))
        self.assertTrue(all(found[uid] is None for uid in (0, 999, 1005, 65534, 2**32 - 1)))

        work = 'work:x:{}:{}:{}:{}:{}'
        usual = ('1002', '1002', 'Work', '/home/work', '/bin/sh')
        variants = [work.format(*usual[:index], value, *usual[index+1:]) for index, values in (
            (0, ('01002', '+1002', ' 1002', '1002 ', '', '-1', 'x', '0', '999', '1001', '65534', '99999999999')),
            (1, ('0', '4294967295', '4294967296', '-1', '', 'x', '+5')),
            (2, ('', 'a,b,c', 'Работа\u2028\x85', '\t')),
            (3, ('/', '', 'home', './home', '//home')),
            (4, ('/usr/sbin/nologin', '/bin/false', '/bin/false/', '/bin/false/.', '/bin/falsey', '/', '', 'sh',
                 '/bin/sh\r', '/bin/..'))) for value in values]
        variants += ['', '#', 'work', 'work:x:1002:1002::/home/work', self.ACCOUNTS['work'] + ':extra',
                     'wo rk' + self.ACCOUNTS['work'][4:], 'wörk' + self.ACCOUNTS['work'][4:],
                     self.ACCOUNTS['work'] + '\nalias:x:1002:7::/:/usr/sbin/nologin',
                     self.ACCOUNTS['work'] + '\nwork:x:1009:1009::/home/work:/bin/sh',
                     self.ACCOUNTS['work'] + '\nwork:x', '+::::::\n' + self.ACCOUNTS['work']]
        for variant in variants:
            with self.subTest(work=variant):
                self.compare(replaced(work=variant), ownership)

        for suffix in (b'\0\n', b'\xff\n', b'#' * 8191 + b'\n', b'#' * 8192, b'#' * 8192 + b'\n', b'#' * 8193):
            with self.subTest(suffix=suffix[:4], length=len(suffix)):
                self.compare(ordinary + suffix, ownership)
        for mapping in ('', 'home', 'home work other child\n', 'home missing work', 'home work\nwork', 'root home'):
            with self.subTest(ownership=mapping):
                self.compare(ordinary, mapping)

    @classmethod
    def fields(cls, name):
        unused, unused, uid, gid, unused, home, shell = cls.ACCOUNTS[name].split(':')
        return [name, uid, gid, home, shell]

    def test_other_unicode_digits_are_refused_more_strictly(self):
        # Python reads these digits as the user ID 1002. The Rust broker refuses
        # the whole database, so the hidden alias cannot go unnoticed.
        alias = 'alias:x:\u0661\u0660\u0660\u0662:7::/home/alias:/bin/sh\n'
        passwd = ('\n'.join(self.ACCOUNTS.values()) + '\n' + alias).encode()
        for uid in self.USERS:
            size = struct.pack('!I', len(passwd))
            self.assertIsNone(self.rust.family(b'F', uid, size, passwd, b'home work\nother child\n'))


@unittest.skipUnless(os.geteuid() == 0, 'root-owned metadata fixtures')
class FileParityTest(ParityCase):
    """Descriptor checks of the broker and of the Python profile tools on the same real files."""

    def build(self, root):
        for name in ('current', 'legacy'):
            (root / name).mkdir()
            (root / name).chmod(0o755)
            self.write(root / name / 'desktops.conf', 'home work\n')
        self.write(root / 'passwd', ''.join(MetadataParityTest.ACCOUNTS[name] + '\n' for name in HOME))

    @staticmethod
    def write(path, content):
        path.write_text(content, encoding='utf-8')
        path.chmod(0o644)

    def test_unsafe_files_are_refused_identically(self):
        def foreign(path):
            change_owner(path, 1001, 1001)

        def linked(path):
            path.rename(path.with_name('moved'))
            path.symlink_to(path.with_name('moved'))

        def fifo(path):
            path.unlink()
            os.mkfifo(path, 0o644)

        accounts, current, legacy = 'passwd', 'current/desktops.conf', 'legacy/desktops.conf'
        shared = {
            'unchanged': lambda root: None,
            'no current file': lambda root: (root / current).unlink(),
            'no current directory': lambda root: ((root / current).unlink(), (root / 'current').rmdir()),
            'unused unsafe legacy file': lambda root: (root / legacy).chmod(0o666)}
        refused = {
            'writable accounts': lambda root: (root / accounts).chmod(0o666),
            'group-writable accounts': lambda root: (root / accounts).chmod(0o664),
            'foreign accounts': lambda root: foreign(root / accounts),
            'missing accounts': lambda root: (root / accounts).unlink(),
            'linked accounts': lambda root: linked(root / accounts),
            'account pipe': lambda root: fifo(root / accounts),
            'writable ownership': lambda root: (root / current).chmod(0o666),
            'foreign ownership': lambda root: foreign(root / current),
            'linked ownership': lambda root: linked(root / current),
            'ownership pipe': lambda root: fifo(root / current),
            'invalid ownership': lambda root: self.write(root / current, 'home home\n'),
            'large ownership': lambda root: self.write(root / current, 'home work\n#' + '#' * 65536),
            'empty ownership': lambda root: self.write(root / current, ''),
            'writable directory': lambda root: (root / 'current').chmod(0o777),
            'foreign directory': lambda root: foreign(root / 'current'),
            'linked directory': lambda root: linked(root / 'current'),
            'unsafe legacy file': lambda root: ((root / current).unlink(), (root / legacy).chmod(0o666)),
            'no ownership': lambda root: ((root / current).unlink(), (root / legacy).unlink())}
        members = [MetadataParityTest.fields(name) for name in HOME]
        for name, change in {**shared, **refused}.items():
            with self.subTest(change=name), tempfile.TemporaryDirectory(dir='/root') as temporary, ExitStack() as cleanup:
                root = Path(temporary)
                self.build(root)
                change(root)
                if name == 'foreign directory':
                    cleanup.callback(os.chown, root / 'current', os.geteuid(), os.getegid())
                paths = [root / accounts, root / 'current', root / 'legacy']
                expected = members if name in shared else None
                store = ConfigStore(*paths[1:])
                self.assertEqual(shared_family(LocalAccounts(paths[0]), store.ownership, 1001), expected)
                self.assertEqual(self.rust.family(b'P', 1001, '\0'.join(map(str, paths)).encode()), expected)


class SocketTest(ParityCase):
    """The accept loop behind a real socket and SO_PEERCRED, with the framing of the client."""

    def setUp(self):
        super().setUp()
        self.groups, self.path = {os.getuid(): HOME}, str(self.directory / 'socket')
        self.rust.configure(1, self.groups)
        self.assertEqual(self.rust.call(b'L', self.path.encode()), b'.')

    def connect(self):
        connection = socket.socket(socket.AF_UNIX)
        self.addCleanup(connection.close)
        connection.settimeout(10)
        connection.connect(self.path)
        return connection

    @staticmethod
    def drain(connection):
        """All bytes until the broker closes; a reset carries no reply either."""
        data = bytearray()
        try:
            while True:
                block = connection.recv(65536)
                if not block:
                    break
                data += block
        except ConnectionResetError:
            pass
        return bytes(data)

    def conversation(self, *frames):
        replies = []
        for frame in frames:
            connection = self.connect()
            protocol.send(connection, frame)
            replies.append(self.drain(connection))
        return replies

    def test_exact_replies_to_one_conversation(self):
        update = protocol.request(ord('U'), value=PNG)
        largest = protocol.request(ord('U'), value=b'image/png\0' + b'\7' * protocol.LIMIT)
        known = hashlib.sha256(b'D' + PNG).digest()
        frames = (protocol.request(ord('G')), update, protocol.request(ord('G'), known),
                  protocol.request(ord('S'), value=TEXT), protocol.request(ord('C')), largest)
        replies, model = self.conversation(*frames), Model(self.groups)
        self.assertEqual([reply[5:6] for reply in replies], [b'Z', b'D', b'N', b'D', b'C', b'D'])
        self.assertEqual(replies[1][38:], PNG)
        for frame, reply in zip(frames, replies):
            expected = model.exchange(os.getuid(), frame)
            self.assertTrue(reply == struct.pack('!I', len(expected)) + expected, frame[:2])

    def test_invalid_streams_are_closed_without_a_reply(self):
        get = struct.pack('!I', 34) + protocol.request(ord('G'))
        update = struct.pack('!I', 34 + len(PNG)) + protocol.request(ord('U'), value=PNG)
        for invalid in (b'', b'\0', struct.pack('!I', 33), struct.pack('!I', protocol.FRAME_LIMIT + 1),
                        get[:-1], update[:-1], struct.pack('!I', 34) + b'\1X' + ZERO):
            with self.subTest(invalid=invalid[:8], length=len(invalid)):
                connection = self.connect()
                connection.sendall(invalid)
                connection.shutdown(socket.SHUT_WR)
                self.assertEqual(self.drain(connection), b'')
        # The interrupted update was not applied, not even in part.
        reply, = self.conversation(protocol.request(ord('G')))
        self.assertEqual(reply[5:6], b'Z')

    def test_an_outsider_is_refused_before_it_sends_anything(self):
        self.rust.configure(1, {})
        self.assertEqual(self.drain(self.connect()), struct.pack('!I', 34) + b'\1E' + ZERO)

    def test_the_fifth_concurrent_request_is_closed_at_once(self):
        idle = [self.connect() for unused in range(4)]
        started = time.monotonic()
        self.assertEqual(self.drain(self.connect()), b'')
        self.assertLess(time.monotonic() - started, 1.5)
        for connection in idle:
            connection.close()

    def test_a_stalled_request_ends_after_its_timeout(self):
        connection = self.connect()
        started = time.monotonic()
        connection.sendall(struct.pack('!I', 34) + b'\1G')
        self.assertEqual(self.drain(connection), b'')
        self.assertGreater(time.monotonic() - started, 1.5)
        self.assertLess(time.monotonic() - started, 5)


if __name__ == '__main__':
    unittest.main()
