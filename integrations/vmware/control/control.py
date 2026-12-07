#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit administration of Karyo VMware exchange; never reads clipboard data."""
import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import pwd
import signal
import stat
import subprocess
import sys
import time

STATE = Path('/run/karyo-vmware-control')
REPORTS = Path('/var/log/karyo-vmware')
MOUNT = '/run/vmblock-fuse'
UNIT = r'run-vmblock\x2dfuse.mount'
AGENTS = ('/usr/bin/karyo-vmware-agent',)
HELPERS = ('/usr/bin/karyo-xclipboard',)
NAMESPACES = ('mnt', 'net', 'user', 'pid', 'ipc', 'uts', 'cgroup')
COMPOSITOR = '/usr/bin/labwc'
ENV_KEYS = ('DISPLAY', 'WAYLAND_DISPLAY', 'XAUTHORITY', 'XDG_SESSION_TYPE', 'XDG_SESSION_ID',
            'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS', 'OPENKARYON_VMWARE_DISPLAY_SYNC', 'KARYO_VMWARE_DISPLAY_SYNC')


def run(args, timeout=5):
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                            env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'})
    if result.returncode:
        raise RuntimeError('Command failed: ' + args[0])
    return result.stdout.strip()


@dataclass(frozen=True)
class Process:
    pid: int
    parent: int
    uid: int
    start: int
    state: str
    cgroup: str
    kind: str


def process(pid, proc=Path('/proc')):
    path = proc / str(pid)
    try:
        before = (path / 'stat').read_text().rpartition(')')[2].split()
        args = (path / 'cmdline').read_bytes().split(b'\0')
        kind = next((name for name in AGENTS + HELPERS if os.fsencode(name) in args), '')
        if args[0].rsplit(b'/', 1)[-1] == b'vmtoolsd' and (b'vmusr' in args or b'--name=vmusr' in args):
            kind = 'vmusr'
        cgroup = next((line[3:] for line in (path / 'cgroup').read_text().splitlines() if line.startswith('0::')), '')
        after = (path / 'stat').read_text().rpartition(')')[2].split()
        if before[19] != after[19]:
            return None
        return Process(int(pid), int(after[1]), path.stat().st_uid, int(after[19]), after[0], cgroup, kind)
    except (OSError, ValueError, IndexError):
        return None


def processes():
    return [p for path in Path('/proc').iterdir() if path.name.isdecimal() for p in [process(int(path.name))] if p]


def connection(text):
    matches = []
    for line in text.splitlines():
        left, separator, right = line.partition(' - ')
        fields, backend = left.split(), right.split()
        if separator and fields[4:5] == [MOUNT]:
            matches.append((fields, backend))
    if not matches:
        return None
    if len(matches) != 1:
        raise RuntimeError('Ambiguous vmblock mount; refusing recovery')
    fields, backend = matches[0]
    major, _, minor = fields[2].partition(':')
    if fields[3] != '/' or backend[:2] != ['fuse.vmware-vmblock', 'vmware-vmblock'] or major != '0' or not minor.isascii() or not minor.isdecimal():
        raise RuntimeError('Unexpected filesystem at vmblock; refusing recovery')
    return {'mount_id': fields[0], 'connection': minor}


def mount_connection():
    return connection(Path('/proc/self/mountinfo').read_text())


def directory(path, mode):
    path.mkdir(mode=mode, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != mode:
        raise RuntimeError('Unsafe administration directory')


def save(path, data):
    temporary = path.with_name(path.name + '.tmp-' + str(os.getpid()))
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1 or info.st_size > 65536:
            raise RuntimeError('Unsafe saved session metadata')
        return json.load(stream)


def snapshot():
    items = []
    for p in processes():
        if not p.kind:
            continue
        try:
            channel = (Path('/proc') / str(p.pid) / 'wchan').read_text().strip()
        except OSError:
            channel = 'unavailable'
        item = {'pid': p.pid, 'uid': p.uid, 'start': p.start, 'state': p.state,
                'kind': p.kind, 'wait_channel': channel}
        if os.geteuid() == 0 and p.kind == 'vmusr':
            item['threads'] = []
            for thread in (Path('/proc') / str(p.pid) / 'task').glob('[0-9]*'):
                try:
                    item['threads'].append({'tid': int(thread.name), 'stack': (thread / 'stack').read_text()[:4096]})
                except OSError:
                    pass
        items.append(item)
    conn = mount_connection()
    waiting = None
    if conn is not None:
        try:
            waiting = int((Path('/sys/fs/fuse/connections') / conn['connection'] / 'waiting').read_text())
        except OSError:
            pass
    vmusr = [p for p in items if p['kind'] == 'vmusr']
    state = 'blocked' if any(p['state'] == 'D' for p in vmusr) else 'running' if vmusr else 'stopped'
    return {'state': state, 'mount': conn, 'pending_requests': waiting, 'processes': items,
            'note': 'Process state is not an end-to-end host clipboard test; no clipboard content inspected.'}


def active_session():
    key = run(['/usr/bin/loginctl', 'show-seat', 'seat0', '-p', 'ActiveSession', '--value'])
    if not key or not all(c.isascii() and (c.isalnum() or c in '_.-') for c in key):
        raise RuntimeError('No unambiguous active local session')
    values = dict(line.split('=', 1) for line in run(['/usr/bin/loginctl', 'show-session', key,
        '-p', 'User', '-p', 'Active', '-p', 'Remote', '-p', 'Type', '-p', 'Class', '-p', 'Seat', '-p', 'Scope', '-p', 'LockedHint']).splitlines())
    if (values.get('Active') != 'yes' or values.get('Remote') != 'no' or values.get('Seat') != 'seat0'
            or values.get('Class') != 'user' or values.get('Type') not in ('x11', 'wayland') or values.get('LockedHint') != 'no'):
        raise RuntimeError('Unlock the active local graphical session first')
    uid = int(values['User'])
    if not 1000 <= uid < 65534:
        raise RuntimeError('Unexpected active graphical account')
    if os.environ.get('SUDO_UID') and int(os.environ['SUDO_UID']) != uid:
        raise RuntimeError('Run the command as the active graphical user')
    scope = 'session-' + key + '.scope'
    if values.get('Scope') != scope:
        raise RuntimeError('Unexpected native session scope')
    cgroup = '/user.slice/user-' + str(uid) + '.slice/' + scope
    if run(['/usr/bin/systemctl', 'show', scope, '-p', 'ControlGroup', '--value']) != cgroup:
        raise RuntimeError('Unexpected native graphical cgroup')
    return uid, key, cgroup


def capture(uid, session, cgroup, rows):
    agents = [p for p in rows if p.uid == uid and p.cgroup == cgroup and p.kind in AGENTS]
    if len(agents) != 1:
        raise RuntimeError('Expected exactly one Karyo coordinator in the active graphical session')
    agent = agents[0]
    secure_program(agent.kind)
    data = (Path('/proc') / str(agent.pid) / 'environ').read_bytes()
    env = {}
    for entry in data.split(b'\0'):
        key, sep, value = entry.partition(b'=')
        if sep and key.decode(errors='replace') in ENV_KEYS:
            env[key.decode()] = os.fsdecode(value)
    if process(agent.pid) != agent:
        # State may change during reads; compare stable identity separately below.
        current = process(agent.pid)
        if current is None or (current.pid, current.start, current.uid, current.cgroup) != (agent.pid, agent.start, uid, cgroup):
            raise RuntimeError('Coordinator identity changed during capture')
    account = pwd.getpwuid(uid)
    if env.get('XDG_RUNTIME_DIR') != '/run/user/' + str(uid) or not env.get('DISPLAY'):
        raise RuntimeError('Graphical coordinator environment is incomplete')
    return {'schema': 2, 'anchor': capture_anchor(agent, rows), 'uid': uid, 'session': session, 'cgroup': cgroup,
            'boot': Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            'program': agent.kind, 'environment': env, 'home': account.pw_dir}


def object_identity(path):
    info = os.stat(path)
    return [info.st_dev, info.st_ino]


def namespace_identities(pid):
    return {name: object_identity(Path('/proc') / str(pid) / 'ns' / name) for name in NAMESPACES}


def anchor_record(p):
    if p is None:
        raise RuntimeError('Captured compositor exited during validation')
    root = Path('/proc') / str(p.pid)
    return {'pid': p.pid, 'start': p.start, 'uid': p.uid, 'cgroup': p.cgroup,
            'executable': object_identity(root / 'exe'), 'root': object_identity(root / 'root'),
            'namespaces': namespace_identities(p.pid)}


def capture_anchor(agent, rows):
    # The compositor outlives stop/start, including reparented autostart helpers.
    # Capture an actual process, never reconstruct a namespace from the account.
    trusted_file(COMPOSITOR)
    candidates = []
    for p in rows:
        if p.uid != agent.uid or p.cgroup != agent.cgroup or not same(p):
            continue
        try:
            if object_identity(Path('/proc') / str(p.pid) / 'exe') == object_identity(COMPOSITOR):
                candidates.append(p)
        except FileNotFoundError:
            pass
    if len(candidates) != 1:
        raise RuntimeError('Expected one live Karyo compositor in the captured session')
    anchor = anchor_record(candidates[0])
    if anchor['namespaces'] != namespace_identities(agent.pid):
        raise RuntimeError('Coordinator does not share the compositor context')
    with pinned_context(anchor):
        pass
    return anchor


@contextmanager
def pinned_context(anchor):
    descriptors = []
    try:
        pid = anchor['pid']
        pidfd = os.pidfd_open(pid)
        descriptors.append(pidfd)
        current = process(pid)
        if current is None or anchor_record(current) != anchor or not same(current):
            raise RuntimeError('Captured compositor lifetime has ended; log into Karyo again')
        trusted_file(COMPOSITOR)
        if anchor['executable'] != object_identity(COMPOSITOR):
            raise RuntimeError('Captured compositor installation changed')
        namespaces = {}
        for name in NAMESPACES:
            fd = os.open(f'/proc/{pid}/ns/{name}', os.O_RDONLY | os.O_CLOEXEC)
            descriptors.append(fd)
            info = os.fstat(fd)
            if [info.st_dev, info.st_ino] != anchor['namespaces'][name]:
                raise RuntimeError('Graphical namespace changed during capture')
            if name not in ('mnt', 'net') and object_identity(f'/proc/self/ns/{name}') != [info.st_dev, info.st_ino]:
                raise RuntimeError('Unsupported graphical namespace layout')
            namespaces[name] = fd
        root = os.open(f'/proc/{pid}/root', os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        descriptors.append(root)
        info = os.fstat(root)
        if [info.st_dev, info.st_ino] != anchor['root'] or anchor_record(process(pid)) != anchor:
            raise RuntimeError('Graphical root changed during capture')
        yield namespaces, root
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


def enter_context(namespaces, root):
    libc = ctypes.CDLL(None, use_errno=True)
    for name in ('net', 'mnt'):
        if libc.setns(namespaces[name], 0) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
    # setns(mnt) alone retains the caller's old root/cwd references.
    os.fchdir(root)
    os.chroot('.')
    os.chdir('/')


def trusted_file(name):
    for path in (Path(name), *Path(name).parents):
        info = path.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise RuntimeError('Graphical installation is not trusted')


def secure_program(name):
    if name not in AGENTS:
        raise RuntimeError('Unsupported Karyo coordinator')
    trusted_file(name)


def selected(rows, uid, cgroup):
    agents = {p.pid for p in rows if p.kind in AGENTS and p.uid == uid and p.cgroup == cgroup}
    chosen = set(agents)
    while True:
        extra = {p.pid for p in rows if p.uid == uid and p.cgroup == cgroup and p.parent in chosen}
        if extra <= chosen:
            break
        chosen |= extra
    chosen |= {p.pid for p in rows if p.kind == 'vmusr' and p.uid == uid and p.cgroup == cgroup}
    if any(p.kind == 'vmusr' and p.pid not in chosen for p in rows):
        raise RuntimeError('Another session owns VMware; refusing global transfer recovery')
    return [p for p in rows if p.pid in chosen]


def same(p):
    current = process(p.pid)
    return current is not None and current.state != 'Z' and (current.start, current.uid, current.cgroup) == (p.start, p.uid, p.cgroup)


def send(p, number):
    try:
        fd = os.pidfd_open(p.pid)
        try:
            if same(p):
                signal.pidfd_send_signal(fd, number)
        finally:
            os.close(fd)
    except ProcessLookupError:
        pass


def wait_stopped(chosen, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not any(same(p) for p in chosen):
            return True
        time.sleep(.1)
    return not any(same(p) for p in chosen)


def recover_mount():
    captured = mount_connection()
    if captured is not None:
        root = Path('/sys/fs/fuse/connections') / captured['connection']
        directory_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if mount_connection() != captured:
                raise RuntimeError('vmblock changed before abort; retry the command')
            fd = os.open('abort', os.O_WRONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
            with os.fdopen(fd, 'w') as stream:
                stream.write('1\n')
        finally:
            os.close(directory_fd)
        run(['/usr/bin/umount', '--no-canonicalize', '--lazy', MOUNT])
        if mount_connection() is not None:
            raise RuntimeError('Old vmblock mount remains attached')
        deadline = time.monotonic() + 5
        while run(['/usr/bin/systemctl', 'show', UNIT, '-p', 'ActiveState', '--value']) in ('active', 'deactivating'):
            if time.monotonic() > deadline:
                raise RuntimeError('systemd has not observed the detached vmblock mount')
            time.sleep(.1)
    subprocess.run(['/usr/bin/systemctl', 'reset-failed', UNIT], capture_output=True, timeout=5)
    run(['/usr/bin/systemctl', 'start', UNIT], timeout=25)
    if mount_connection() is None:
        raise RuntimeError('vmblock mount did not start')


def wait_paused(agents, seconds=2):
    deadline = time.monotonic() + seconds
    while True:
        current = [process(p.pid) for p in agents if same(p)]
        if all(p is not None and p.state in ('T', 't') for p in current):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError('Coordinator did not pause; recovery cancelled')
        time.sleep(.05)


def stop_workers(chosen, *, reset):
    agents = [p for p in chosen if p.kind in AGENTS]
    try:
        for p in agents:
            send(p, signal.SIGSTOP)
        wait_paused(agents)
        # A supervisor may have forked after the caller's original inventory.
        rows = processes()
        if agents:
            fresh = selected(rows, agents[0].uid, agents[0].cgroup)
            identities = {(p.pid, p.start): p for p in chosen + fresh}
            chosen = list(identities.values())
        workers = [p for p in chosen if p.kind not in AGENTS]
        for p in workers:
            send(p, signal.SIGTERM)
        ended = wait_stopped(workers, 2)
        if reset or not ended:
            recover_mount()
        for p in workers:
            send(p, signal.SIGKILL)
        for p in agents:
            send(p, signal.SIGTERM)
    finally:
        for p in agents:
            send(p, signal.SIGCONT)
    if not wait_stopped(chosen, 4):
        for p in agents:
            send(p, signal.SIGKILL)
        if not wait_stopped(chosen, 2):
            raise RuntimeError('Captured VMware processes remain blocked; diagnostic report retained')



def launch(context, uid, session, cgroup):
    if (context.get('schema'), context.get('uid'), context.get('session'), context.get('cgroup'), context.get('boot')) != (
            2, uid, session, cgroup, Path('/proc/sys/kernel/random/boot_id').read_text().strip()):
        raise RuntimeError('Saved metadata belongs to a different login; log into Karyo again')
    secure_program(context['program'])
    account = pwd.getpwuid(uid)
    env = {key: value for key, value in context['environment'].items() if key in ENV_KEYS}
    env.update(HOME=account.pw_dir, USER=account.pw_name, LOGNAME=account.pw_name, PATH='/usr/local/bin:/usr/bin:/bin', LANG='C.UTF-8')
    target = Path('/sys/fs/cgroup') / cgroup.lstrip('/') / 'cgroup.procs'
    if target.is_symlink() or target.stat().st_uid != 0:
        raise RuntimeError('Untrusted graphical session cgroup')
    cgroup_fd = os.open(target, os.O_WRONLY | os.O_NOFOLLOW)
    groups = os.getgrouplist(account.pw_name, account.pw_gid)
    def start(namespaces, root):
        def enter_session():
            os.write(cgroup_fd, str(os.getpid()).encode())
            enter_context(namespaces, root)
            for fd in (cgroup_fd, root, *namespaces.values()):
                os.close(fd)
            os.setgroups(groups)
            os.setgid(account.pw_gid)
            os.setuid(uid)
            os.chdir(account.pw_dir)
            os.umask(0o077)
        return subprocess.Popen(['/usr/bin/python3', '-I', context['program']], stdin=subprocess.DEVNULL,
            stdout=log_fd, stderr=log_fd, env=env, cwd='/', preexec_fn=enter_session,
            pass_fds=(cgroup_fd, root, *namespaces.values()), start_new_session=True)
    log_fd = None
    try:
        with pinned_context(context['anchor']) as (namespaces, root):
            if context['anchor']['uid'] != uid or context['anchor']['cgroup'] != cgroup:
                raise RuntimeError('Captured compositor does not belong to this session')
            log_fd = os.open(REPORTS / 'agent.log', os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            child = start(namespaces, root)
    finally:
        os.close(cgroup_fd)
        if log_fd is not None:
            os.close(log_fd)
    known = {}
    try:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            rows = processes()
            own = {child.pid}
            while True:
                extra = {p.pid for p in rows if p.parent in own and p.uid == uid and p.cgroup == cgroup}
                if extra <= own:
                    break
                own |= extra
            known.update({(p.pid, p.start): p for p in rows if p.pid in own})
            # Keep the child unreaped until failed-launch cleanup has completed.
            if os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                raise RuntimeError('Coordinator exited; inspect /var/log/karyo-vmware/agent.log')
            if any(p.kind == 'vmusr' and p.pid in own and p.state not in ('D', 'Z') for p in rows):
                return
            time.sleep(.2)
        raise RuntimeError('Coordinator started but vmusr did not become ready; inspect the diagnostic report')
    except BaseException:
        # Never turn a failed launch into an apparently healthy subsequent start.
        stop_workers(list(known.values()), reset=False)
        child.wait(timeout=3)
        raise


def enter_administration_view():
    # sudo does not leave the graphical mount namespace. systemd owns vmblock
    # in PID 1's view, so both the abort/unmount and unit start must use it.
    for name in ('user', 'pid'):
        if object_identity(f'/proc/self/ns/{name}') != object_identity(f'/proc/1/ns/{name}'):
            raise RuntimeError('Administration requires the host user and PID namespaces')
    trusted_file('/usr/lib/systemd/systemd')
    if object_identity('/proc/1/exe') != object_identity('/usr/lib/systemd/systemd'):
        raise RuntimeError('Expected the native systemd owner')
    mount = os.open('/proc/1/ns/mnt', os.O_RDONLY | os.O_CLOEXEC)
    try:
        root = os.open('/proc/1/root', os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            libc = ctypes.CDLL(None, use_errno=True)
            if libc.setns(mount, 0) != 0:
                error = ctypes.get_errno()
                raise OSError(error, os.strerror(error))
            os.fchdir(root)
            os.chroot('.')
            os.chdir('/')
        finally:
            os.close(root)
    finally:
        os.close(mount)


def manage(verb):
    enter_administration_view()
    if run(['/usr/bin/systemd-detect-virt', '--vm']) != 'vmware':
        raise RuntimeError('This command manages VMware guests only')
    directory(STATE, 0o700)
    directory(REPORTS, 0o700)
    fd = os.open(STATE / 'lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        uid, session, cgroup = active_session()
        rows = processes()
        agents = [p for p in rows if p.uid == uid and p.cgroup == cgroup and p.kind in AGENTS]
        context_path = STATE / (str(uid) + '.json')
        if agents:
            context = capture(uid, session, cgroup, rows)
            save(context_path, context)
        elif verb == 'stop':
            if any(p.kind == 'vmusr' for p in rows):
                raise RuntimeError('vmusr has no captured Karyo coordinator; refusing an unowned stop')
            print('VMware exchange is already stopped.')
            return 0
        else:
            context = load(context_path)
        report = REPORTS / (time.strftime('%Y%m%d-%H%M%S') + '-' + str(os.getpid()) + '.json')
        save(report, {'action': verb, 'before': snapshot()})
        print('Diagnostic report: ' + str(report), flush=True)
        if verb == 'start' and agents:
            print('VMware coordinator is already running; use restart to recover exchange.')
            return 0
        chosen = selected(rows, uid, cgroup)
        if agents:
            stop_workers(chosen, reset=verb == 'restart')
        elif verb == 'restart':
            if chosen:
                raise RuntimeError('Orphan VMware workers require administrator review')
            recover_mount()
        if verb != 'stop':
            # Recheck native foreground identity after potentially slow cleanup.
            if active_session() != (uid, session, cgroup):
                raise RuntimeError('Active desktop changed; run start from the intended desktop')
            launch(context, uid, session, cgroup)
        save(report, {'action': verb, 'before': load(report)['before'], 'after': snapshot()})
        print('VMware exchange ' + ('stopped. Use karyo-vmware start to resume.' if verb == 'stop' else 'started. Recopy the source file or text and paste again.'))
        return 0
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Manage Karyo VMware clipboard and drag/drop without restarting the desktop.')
    parser.add_argument('command', choices=('status', 'doctor', 'start', 'stop', 'restart'))
    parser.add_argument('--json', action='store_true', help='Machine-readable status/doctor output')
    args = parser.parse_args(argv)
    try:
        if args.command in ('status', 'doctor'):
            state = snapshot()
            if args.json or args.command == 'doctor':
                print(json.dumps(state, indent=2))
            else:
                print('VMware exchange: ' + state['state'])
                print('vmblock: ' + (str(state['mount']['connection']) if state['mount'] else 'not mounted'))
                print('Pending FUSE requests: ' + (str(state['pending_requests']) if state['pending_requests'] is not None else 'use sudo karyo-vmware doctor'))
                for p in state['processes']:
                    print(f"  PID {p['pid']} uid={p['uid']} state={p['state']} {p['kind']}")
                print(state['note'])
            return 0 if state['state'] == 'running' else 3
        if os.geteuid() != 0:
            os.execv('/usr/bin/sudo', ['/usr/bin/sudo', '--', '/usr/bin/karyo-vmware', args.command])
        return manage(args.command)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print('karyo-vmware: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
