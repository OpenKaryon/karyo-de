# SPDX-License-Identifier: GPL-3.0-or-later
"""`karyo-profile-clipboard --serve` for real users, started like by systemd.

KARYO_CLIPBOARD_BROKER names the built production binary, which has fixed paths.
The test therefore runs as root on a disposable host and hides /etc and /run in a
private mount namespace. It never sees real accounts or a real clipboard socket.
"""
import contextlib
import hashlib
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import unittest

PROFILES = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROFILES))
from clipboard_fixture import PNG, TEXT
from karyo_profiles import clipboard

BROKER = os.environ.get('KARYO_CLIPBOARD_BROKER')
NAMESPACE = ('/usr/bin/unshare', '--mount', '--propagation', 'private', '--')
SERVICE_UID = 64123  # Like DynamicUser=yes: not an account of this system.
ACCOUNTS = ''.join(f'{name}:x:{uid}:{uid}::/home/{name}:/bin/sh\n' for name, uid in (
    ('home', 1001), ('work', 1002), ('other', 1003), ('child', 1004)))
FAMILIES = 'home work\nother child\n'
PASSWD, OWNERSHIP = '/etc/passwd', '/etc/karyo/desktops.conf'
CONTENT = {b'': 'nothing', TEXT: 'text', PNG: 'png'}


def inside(outer_namespace, entry):
    """Runs in the private mount namespace and prints the program of the service."""
    if os.stat('/proc/self/ns/mnt').st_ino == int(outer_namespace):
        raise SystemExit('Refusing to hide /etc and /run outside a private mount namespace')
    os.umask(0o022)
    for target in ('/etc', '/run'):
        subprocess.run(['/usr/bin/mount', '-t', 'tmpfs', '-o', 'mode=0755', 'tmpfs', target], check=True)
    os.mkdir('/etc/karyo')
    os.mkdir('/run/karyo')
    publish(PASSWD, ACCOUNTS)
    publish(OWNERSHIP, FAMILIES)
    program = sharing(entry)
    refusals(entry)
    print(program)


def publish(path, content):
    """Replace a metadata file atomically, like the account tools do."""
    temporary = Path(path + '.new')
    temporary.write_text(content, encoding='utf-8')
    temporary.chmod(0o644)
    temporary.replace(path)


def bind(path=clipboard.SOCKET, mode=0o666, kind=socket.SOCK_STREAM, listen=True):
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    result = socket.socket(socket.AF_UNIX, kind)
    result.bind(path)
    os.chmod(path, mode)
    if listen:
        result.listen(16)
    return result


def become(uid):
    os.setgroups([])
    os.setresgid(uid, uid, uid)
    os.setresuid(uid, uid, uid)


def start(entry, listener, uid=SERVICE_UID, **variables):
    """Become the service in a child process, with the socket as descriptor 3."""
    errors = tempfile.TemporaryFile()
    child = os.fork()
    if not child:
        try:
            os.dup2(os.open(os.devnull, os.O_RDWR), 1)
            os.dup2(errors.fileno(), 2)
            if listener is None:
                os.closerange(3, 1024)
            else:
                os.dup2(listener.fileno(), 3)
                os.set_inheritable(3, True)
            become(uid)
            os.execve(entry, [entry, '--serve'], {
                'LISTEN_PID': str(os.getpid()), 'LISTEN_FDS': '1', 'LISTEN_FDNAMES': 'clipboard', **variables})
        except BaseException:
            traceback.print_exc()
        finally:
            sys.stderr.flush()
            os._exit(126)
    return child, errors


def wait(child, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found, status = os.waitpid(child, os.WNOHANG)
        if found:
            return os.waitstatus_to_exitcode(status)
        time.sleep(.01)
    os.kill(child, signal.SIGKILL)
    os.waitpid(child, 0)
    return None


def ask(uid, operation=None, value=b'', known=clipboard.ZERO):
    """The reply to a process that really has this user ID. Without an operation
    it sends nothing, because outsiders are refused before their request."""
    reader, writer = os.pipe()
    child = os.fork()
    if not child:
        code = 1
        try:
            become(uid)
            clipboard.socket_path()
            with socket.socket(socket.AF_UNIX) as connection, open(writer, 'wb') as output:
                connection.settimeout(10)
                connection.connect(clipboard.SOCKET)
                if operation:
                    clipboard.send(connection, clipboard.request(ord(operation), known, value))
                output.write(clipboard.receive(connection))
            code = 0
        except BaseException:
            traceback.print_exc()
        finally:
            sys.stderr.flush()
            os._exit(code)
    os.close(writer)
    with open(reader, 'rb') as stream:
        reply = stream.read()
    if wait(child) != 0:
        return None
    kind, revision, value = clipboard.parse_response(reply)
    if kind == b'N' and revision != known:
        raise AssertionError('The broker confirmed another revision than the known one')
    return kind.decode(), CONTENT.get(value, 'unknown')


@contextlib.contextmanager
def service(entry):
    # Like systemd, this process keeps the socket open: connections can wait in
    # its queue until the service is ready.
    with bind() as listener:
        child, errors = start(entry, listener)
        try:
            yield child
        except BaseException:
            errors.seek(0)
            print('Service diagnostics:', errors.read().decode(errors='replace'), file=sys.stderr)
            raise
        finally:
            os.kill(child, signal.SIGTERM)
            code = wait(child)
        if code != -signal.SIGTERM:
            raise AssertionError(f'The service ended with {code} instead of SIGTERM')


def sharing(entry):
    def expect(situation, reply, kind, content='nothing'):
        if reply != (kind, content):
            raise AssertionError(f'{situation}: expected {kind} with {content}, received {reply}')

    with service(entry) as child:
        expect('new broker', ask(1001, 'G'), 'Z')
        program = os.readlink(f'/proc/{child}/exe')
        expect('home publishes', ask(1001, 'U', PNG), 'D', 'png')
        expect('work receives', ask(1002, 'G'), 'D', 'png')
        expect('work knows it', ask(1002, 'G', known=hashlib.sha256(b'D' + PNG).digest()), 'N')
        expect('another family sees nothing', ask(1003, 'G'), 'Z')
        expect('another family publishes', ask(1004, 'U', TEXT), 'D', 'text')
        expect('a seed does not replace', ask(1002, 'S', TEXT), 'D', 'png')
        for uid in (0, 1005, SERVICE_UID):
            expect(f'outsider {uid}', ask(uid), 'E')

        publish(PASSWD, ACCOUNTS)  # The same content in a new file.
        expect('new account generation', ask(1002, 'G'), 'Z')
        expect('new account generation for everybody', ask(1003, 'G'), 'Z')
        expect('home publishes again', ask(1001, 'U', TEXT), 'D', 'text')
        publish(OWNERSHIP, '# note\n' + FAMILIES)
        expect('a comment changes nothing', ask(1002, 'G'), 'D', 'text')
        publish(OWNERSHIP, 'home\nother child work\n')
        expect('work moved to another family', ask(1002, 'G'), 'Z')
        expect('home shares with nobody', ask(1001), 'E')

        publish(OWNERSHIP, FAMILIES)
        expect('home clears', ask(1001, 'C'), 'C')
        os.chmod(OWNERSHIP, 0o666)
        expect('writable ownership', ask(1002), 'E')
        os.chmod(OWNERSHIP, 0o644)
        expect('writable ownership was forgotten', ask(1002, 'G'), 'Z')

        expect('home seeds', ask(1001, 'S', PNG), 'D', 'png')
        publish(PASSWD, ACCOUNTS + 'alias:x:1002:1002::/home/alias:/bin/sh\n')
        expect('ambiguous user', ask(1002), 'E')
        expect('family of an ambiguous user', ask(1001), 'E')
        expect('unrelated family', ask(1003, 'G'), 'Z')
        publish(PASSWD, ACCOUNTS.replace('/home/work:/bin/sh', '/home/work:/usr/sbin/nologin'))
        expect('family of a disabled user', ask(1001), 'E')
        os.unlink(PASSWD)
        expect('no account database', ask(1001), 'E')

        publish(PASSWD, ACCOUNTS)
        os.rename('/etc/karyo', '/etc/moved')
        expect('no ownership', ask(1001), 'E')
        os.mkdir('/etc/openkaryon')
        publish('/etc/openkaryon/desktops.conf', FAMILIES)
        expect('legacy ownership', ask(1001, 'S', TEXT), 'D', 'text')
        os.rename('/etc/moved', '/etc/karyo')
        expect('equal current ownership', ask(1002, 'G'), 'D', 'text')

    with service(entry):
        expect('restarted broker', ask(1002, 'G'), 'Z')
    return program


def refusals(entry):
    """Every violation of the activation contract ends the service at once."""
    def attempt(situation, listener, **options):
        child, errors = start(entry, listener, **options)
        code = wait(child)
        errors.seek(0)
        message = errors.read().decode(errors='replace')
        if code != 1 or 'karyo-profile-clipboard: fixed unprivileged listener is unavailable' not in message:
            raise AssertionError(f'{situation}: exit status {code}, {message!r}')

    with bind() as listener:
        attempt('root', listener, uid=0)
        attempt('another process', listener, LISTEN_PID='1')
        attempt('two descriptors', listener, LISTEN_FDS='2')
        attempt('another name', listener, LISTEN_FDNAMES='other')
        attempt('no descriptor', None)
        with bind('/run/karyo/other.sock') as other:
            attempt('another address', other)
        os.chmod('/run/karyo', 0o777)
        attempt('writable directory', listener)
        os.chmod('/run/karyo', 0o755)
        os.chown(clipboard.SOCKET, 1001, 1001)
        attempt('foreign socket', listener)
    for situation, options in (('private socket', {'mode': 0o600}), ('socket that does not listen', {'listen': False}),
                               ('datagram socket', {'kind': socket.SOCK_DGRAM, 'listen': False})):
        with bind(**options) as listener:
            attempt(situation, listener)


@unittest.skipUnless(BROKER and os.geteuid() == 0, 'needs KARYO_CLIPBOARD_BROKER and root on a disposable host')
class ServiceTest(unittest.TestCase):
    def setUp(self):
        probe = subprocess.run([*NAMESPACE, '/usr/bin/mount', '-t', 'tmpfs', 'tmpfs', '/run'],
                               capture_output=True, text=True, timeout=10)
        if probe.returncode:
            self.skipTest('private mounts are unavailable here: ' + probe.stderr.strip())
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_real_users_share_only_within_their_family(self):
        # The service needs these two files and no Python module next to them.
        entry, broker = self.root / 'karyo-profile-clipboard', self.root / 'karyo/profile-clipboard-broker'
        template = (PROFILES / 'rust/clipboard/entrypoint.in').read_text(encoding='utf-8')
        entry.write_text(template.replace('@CMAKE_INSTALL_FULL_LIBEXECDIR@', str(self.root)), encoding='utf-8')
        broker.parent.mkdir()
        shutil.copyfile(BROKER, broker)
        for path in (self.root, entry, broker.parent, broker):
            path.chmod(0o755)  # The unprivileged service user has to reach them.

        namespace = str(os.stat('/proc/self/ns/mnt').st_ino)
        result = subprocess.run([*NAMESPACE, sys.executable, '-B', __file__, '--inside', namespace, str(entry)],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr[-4000:])
        self.assertEqual(result.stdout, f'{broker}\n')


if __name__ == '__main__':
    if sys.argv[1:2] == ['--inside']:
        inside(*sys.argv[2:])
    else:
        unittest.main()
