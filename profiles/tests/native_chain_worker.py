# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the installed worker protocol in an anonymous graphical guest."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import secrets
import select
import subprocess as sp
import termios
import time

from dbus.mainloop.glib import DBusGMainLoop
import main as guest
from native_vpn_chain_desktop import activate, login, logout, revisit
from native_vpn_chain_services import require
from karyo_profiles.chain_worker import DIRECTORY
from karyo_profiles.worker_declaration import DIRECTORY as WORKERS
from karyo_profiles.worker_service import DesktopWorkers
from karyo_profiles.worker_unit import ENTRY


CLIENT = """
import dbus, json, os, signal, socket, uuid
from pathlib import Path
bus = dbus.SystemBus()
name = 'org.karyo.DesktopWorkers1'
owner = bus.get_name_owner(name)
assert bus.get_unix_user(owner) == 0
assert os.environ['XDG_RUNTIME_DIR'] == '/run/user/' + str(os.getuid())
assert (Path(os.environ['XDG_RUNTIME_DIR']) / os.environ['WAYLAND_DISPLAY']).is_socket()
api = dbus.Interface(bus.get_object(owner, '/org/karyo/DesktopWorkers1', introspect=False), name)
request = uuid.uuid4().hex
descriptor = api.Activate('org.example.Outer', request, timeout=115).take()
with os.fdopen(descriptor, 'rb') as stream:
    result = json.load(stream)
assert result['request'] == request and result['gui']['pid'] == os.getpid()
assert result['owner']['bus_owner'] == owner
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
    peer.settimeout(8)
    peer.connect(result['endpoint']['path'])
    peer.sendall(json.dumps({'operation':'bootstrap-digest'}).encode())
    assert json.loads(peer.recv(4096))['prepared_sha256'] == result['prepared_sha256']
api.Release(result['worker']['id'], dbus.UInt64(1), timeout=30)
signal.pause()
"""


def write(path, data, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as out:
        out.write(data)
    path.chmod(mode)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def install_authority():
    # The guest boots directly to its test service, without sockets.target.
    # Some distributions use socket activation instead of a setuid helper.
    if Path('/usr/lib/systemd/system/polkit-agent-helper.socket').exists():
        sp.run(['systemctl', 'start', 'polkit-agent-helper.socket'], check=True, timeout=10)
    write(ENTRY, '#!/usr/bin/python3 -I\nimport sys\nsys.path.insert(0,"/lab")\n'
          'from karyo_profiles.worker_entry import main\nraise SystemExit(main())\n', 0o755)
    write('/usr/share/polkit-1/actions/org.karyo.desktops.policy',
          Path('policy.in').read_text().replace('@CMAKE_INSTALL_FULL_LIBEXECDIR@', '/usr/libexec'))


def install():
    install_authority()
    write('/usr/lib/qa-client.py', CLIENT)
    binary = os.path.realpath('/usr/bin/python3')
    argv = [binary, '-I', '-B', '/lab/tests/native_worker_fixture.py']
    worker = dict(version=1, id='org.example.Outer', revision='1.0', argv=argv,
                  recover_argv=argv + ['--recover'], ready_seconds=30, cleanup_seconds=30,
                  capabilities=['CAP_NET_ADMIN', 'CAP_NET_RAW'], stop_application=True,
                  resources=dict(interfaces=['karyo-fixture0'],
                                 route_tables=[dict(family='ipv4', table=42000)],
                                 rule_tables=[dict(family='ipv4', table=42000)],
                                 route_protocols=[dict(family=f, table=254, protocol=200)
                                                  for f in ('ipv4', 'ipv6')],
                                 nft_tables=[['inet', 'karyo_fixture']]))
    digest = write(WORKERS / 'org.example.Outer.json', json.dumps(worker))
    return write(DIRECTORY / 'org.example.Outer.json', json.dumps(dict(
        version=1, id=worker['id'], worker_sha256=digest, argv=[binary, '-I', '-B', '/usr/lib/qa-client.py'])))


@contextmanager
def agent(pid):
    # Anonymous guest password, passed solely over stdin and the hidden prompt.
    password = secrets.token_hex(24).encode() + b'\n'
    sp.run(['chpasswd'], input=b'qauser:' + password, check=True, timeout=10)
    reader, writer = os.pipe()
    master, slave = pty.openpty()

    def terminal():
        os.setsid()
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)

    proc = sp.Popen(['setpriv', '--reuid=1003', '--regid=1003', '--clear-groups',
                     'pkttyagent', '--process', str(pid), '--notify-fd', str(writer)],
                    stdin=slave, stdout=slave, stderr=slave, pass_fds=(writer,), preexec_fn=terminal,
                    env={'PATH': '/usr/bin:/usr/sbin', 'LANG': 'C.UTF-8', 'HOME': '/home/qauser'})
    os.close(slave)
    os.close(writer)
    try:
        require(select.select([reader], [], [], 12)[0] and not os.read(reader, 1)
                and proc.poll() is None, 'No native test authorization agent')
        answered = False
        output = bytearray()

        def respond():
            nonlocal answered
            require(proc.poll() is None, 'Test agent exited')
            if select.select([master], [], [], .01)[0]:
                output.extend(os.read(master, 4096))
            if not answered and b'Password:' in output and not termios.tcgetattr(master)[3] & termios.ECHO:
                os.write(master, password)
                answered = True
                print('PASS native password prompt answered in disposable guest', flush=True)
            return answered

        yield respond
    finally:
        proc.terminate()
        proc.wait(timeout=6)
        os.close(reader)
        os.close(master)


def exercise(registry, child):
    with registry.store.locked():
        digest = registry.chain_plans[child.manager.account.uid].outer_digest
        producer = DesktopWorkers.for_outer(registry, child, digest)
        outer = producer.outer
        require(child.journal.snapshot()['schema'] == 31, 'Missing outer client receipt')
    observed = False
    with agent(outer.unit.identity.pid) as respond:
        deadline = time.monotonic() + 135
        while time.monotonic() < deadline:
            producer.poll()
            answered = respond()
            if outer.workers.live and not observed:
                with registry.store.locked():
                    resources = outer.package.worker.declaration.resources
                    require(all(resources.present(outer.network.network).values()), 'Incomplete outer claims')
                    require(outer.workers.occupied(), 'Missed live tunnel')
                    observed = True
                    print('PASS outer worker holds TUN, routes, rule and table', flush=True)
            if observed and not outer.workers.live:
                break
            if outer.unit.process.exited(outer.unit.pidfd):
                raise RuntimeError('Client ended during activation')
            time.sleep(.04)
        require(answered and observed and not outer.workers.live
                and any(r['release'] for r in producer.requests.values()), 'No confirmed activation and release')
    with registry.store.locked():
        outer.package.worker.declaration.resources.absent(outer.network.network)
        require(not outer.workers.occupied(), 'Remaining outer links')
        from karyo_profiles.chain_caller import OuterClientUnit
        observed_unit = OuterClientUnit.for_removal(outer.network.network, outer.proof)
        try:
            require(observed_unit.identity == outer.unit.identity, 'Lost caller identity on recovery')
        finally:
            observed_unit.process.close(observed_unit.pidfd)
        outer.close()
        require(OuterClientUnit.for_removal(outer.network.network, outer.proof).closed,
                'Caller remained live after close')
        record = child.journal.record(child.token)
        require(not {'outer_client', 'outer_workers'} & record.keys(), 'Stale outer resources')
    print('PASS outer activation with self authorization, TUN and retirement', flush=True)


def main():
    guest.install()
    digest = install()
    DBusGMainLoop(set_as_default=True)
    store = guest.ConfigStore()
    with store.locked():
        neighbor = guest.create_network(store, 1002)
    with guest.RuntimeJournal() as journal, login(store, neighbor) as source:
        registry = guest.SessionRegistry(journal, store)
        path = activate(registry, source, neighbor, outer_digest=digest)
        try:
            exercise(registry, next(iter(registry.profiles.values())))
        except Exception:
            sp.run(['journalctl', '--no-pager', '-o', 'cat', '-n', '20', '-u', 'polkit.service'], timeout=6)
            sp.run(['journalctl', '--no-pager', '-o', 'cat', '-n', '10',
                    '-u', 'karyo-outer-client-*', '-u', 'karyo-worker-*'], timeout=6)
            raise
        with store.locked():
            child, = registry.profiles.values()
            stopped, _ = child.chain_forwarder.session_path(path.policy)
            require(stopped != path and not child.network.network.controller.renew(path),
                    'The old generation remained usable after release')
        revisit(registry, source, neighbor, stopped)
        logout(registry)
    with store.locked():
        neighbor.verify()
        neighbor.close()
    from native_vpn_chain_physical import cleanup
    cleanup()
    require(not list(Path('/run/netns').iterdir()), 'Leftover login network')


if __name__ == '__main__':
    main()
