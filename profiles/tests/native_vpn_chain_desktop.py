# SPDX-License-Identifier: GPL-3.0-or-later
"""Active seat exercise inside the private, diskless test guest."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time

from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.logind import Sessions
from karyo_profiles.model import Ownership
from native_vpn_chain_services import require


HOME = Path('/home/qauser')
ENV = 'WLR_BACKENDS=headless\nWLR_RENDERER=pixman\nWLR_HEADLESS_OUTPUTS=1\nWLR_LIBINPUT_NO_DEVICES=1\nQT_LOGGING_RULES=karyo.desktop.launch.debug=true\n'


def wait(check, reason, seconds=25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(.25)
    raise RuntimeError(reason)


def as_user(*argv, uid=1003, check=True):
    runtime = '/run/user/' + str(uid)
    home = '/home/qaowner' if uid == 1002 else str(HOME)
    return subprocess.run(['setpriv', f'--reuid={uid}', f'--regid={uid}', '--clear-groups',
                           'env', 'HOME=' + home, 'XDG_RUNTIME_DIR=' + runtime,
                           'DBUS_SESSION_BUS_ADDRESS=unix:path=' + runtime + '/bus',
                           'WAYLAND_DISPLAY=wayland-0', *argv],
                          timeout=15, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check)


def shell(uid):
    return not as_user('busctl', '--user', '--no-pager', 'status', 'org.karyo.Shell',
                       uid=uid, check=False).returncode


ECHO = """
import socket, sys
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
    receiver.bind((sys.argv[1], 45833))
    while True:
        message, address = receiver.recvfrom(64)
        if address[0] == sys.argv[2]:
            receiver.sendto(message, address)
"""


def check_neighbor(neighbor):
    require(shell(1002), 'Lost the original shell')
    neighbor.verify()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        client.settimeout(4)
        client.connect((neighbor.spec.guest, 45833))
        nonce = secrets.token_bytes(32)
        client.send(nonce)
        require(client.recv(64) == nonce, 'Missing original session response')


@contextmanager
def login(store, neighbor):
    # Both logins have real headless compositors and separate user buses.
    for file, line in [('passwd', 'qaowner:x:1002:1002::/home/qaowner:/bin/sh'),
                       ('group', 'qaowner:x:1002:'), ('shadow', 'qaowner:!:19000:0:99999:7:::')]:
        with Path('/etc', file).open('a') as stream:
            stream.write(line + '\n')
    subprocess.run(['chpasswd'], input=b'qaowner:' + secrets.token_hex(32).encode() + b'\n', check=True)
    Path('/home/qaowner').mkdir()
    os.chown('/home/qaowner', 1002, 1002)
    with store.locked():
        store.save_ownership(Ownership((('qaowner', 'qauser'),)))
    Path('/lab/echo.py').write_text(ECHO)
    echo = f'/usr/bin/python3 -I /lab/echo.py {neighbor.spec.guest} {neighbor.spec.host} &\n'
    for home, uid, extra in [(HOME, 1003, ''), (Path('/home/qaowner'), 1002, echo)]:
        config = home / '.config/karyo'
        config.mkdir(parents=True)
        (config / 'session.env').write_text(ENV + extra)
        for entry in (config.parent, config, config / 'session.env'):
            os.chown(entry, uid, uid)
    require(Path('/sys/class/tty/tty0/active').read_text().strip() == 'tty1', 'Unexpected foreground VT')
    subprocess.run(['systemd-run', '--quiet', '--collect', '--unit=qa-origin.service',
                    '--uid=1002', '--gid=1002', '-p', 'PAMName=karyo-desktop',
                    '-p', 'NetworkNamespacePath=' + neighbor.path, '-p', 'StandardInput=tty-fail',
                    '-p', 'TTYPath=/dev/tty1', '--setenv=XDG_SEAT=seat0', '--setenv=XDG_VTNR=1',
                    '--setenv=XDG_SESSION_TYPE=wayland', '--setenv=XDG_SESSION_CLASS=user',
                    '--setenv=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1002/bus',
                    '--setenv=HOME=/home/qaowner', '-p', 'WorkingDirectory=/home/qaowner',
                    '--', '/usr/libexec/karyo/profile-session-entry'], check=True, timeout=15)
    sessions = Sessions()
    source = wait(lambda: next((s for s in sessions.all() if s.uid == 1002 and s.active), None),
                  'Source did not acquire the initial seat')
    try:
        wait(lambda: shell(1002), 'The original shell did not start')
        with store.locked():
            check_neighbor(neighbor)
        yield source
        require(sessions.get(source.id).active and sessions.seat_active() == source.id,
                'The registry did not return to the original seat')
        with store.locked():
            check_neighbor(neighbor)
        print('PASS original desktop regained the seat and exchanged data', flush=True)
    finally:
        if any(s.id == source.id for s in sessions.owners(1002)):
            sessions.command.run('terminate-session', source.id, timeout=5)
        wait(lambda: not sessions.owners(1002), 'Source did not retire')


# The launched program receives no namespace arguments or special privileges.
# The destination is on the adjacent carrier segment. There is a connected
# route even before the default route or either client is installed.
PROBE = """
import json, os, socket
from pathlib import Path
def identity(path):
    stat = os.stat(path)
    return [stat.st_dev, stat.st_ino]
answer = socket.gethostbyname('peer.workspace.test.')
with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
    sender.sendto(b'qa', ('10.20.2.1', 45832))
result = Path.home() / 'response'
result.write_text(json.dumps([os.getuid(), identity('/proc/self/ns/net'),
                              identity('/run/dbus/system_bus_socket'), answer,
                              os.environ['WAYLAND_DISPLAY'], int(os.environ['LABWC_PID'])]))
result.rename(result.with_suffix('.json'))
"""


REQUEST = """
import subprocess, time
reply = Path.home() / 'requested.json'
if not reply.exists():
    deadline = time.monotonic() + 165
    (Path.home() / 'choice.pid').write_text(str(os.getpid()))
    while not Path('/lab/choice-ready').exists() and time.monotonic() < deadline:
        time.sleep(.15)
    desired = Path('/lab/choice-ready').read_text()
    change = subprocess.run(['/usr/bin/karyo-desktops', 'chain-loss', desired],
                            timeout=60, capture_output=True)
    choice = Path.home() / 'choice.tmp'
    choice.write_text(json.dumps([change.returncode, json.loads(change.stdout) if not change.returncode else None]))
    choice.rename(choice.with_suffix('.json'))
    while not Path('/lab/request-ready').exists() and time.monotonic() < deadline:
        time.sleep(.15)
    proc = subprocess.run(['/usr/bin/karyo-desktops', 'chain-start'], timeout=165, capture_output=True)
    stages = (b'not authorized', b'not be found', b'active local', b'ancestry', b'permission denied',
              b'not enabled', b'timed out', b'not finish', b'caller', b'authentication', b'denied')
    value = (json.loads(proc.stdout) if not proc.returncode else
             [part.decode() for part in stages if part in proc.stderr.lower()])
    tmp = reply.with_suffix('.tmp')
    tmp.write_text(json.dumps([proc.returncode, value]))
    tmp.rename(reply)
"""


def observe(network):
    prefix = ['ip', 'netns', 'exec', network.owner.name + '-inner', 'nft']
    rules = b"""
table inet qa {
    chain before {
        type filter hook forward priority -20; policy accept;
        iifname "apps" ip daddr 10.20.2.1 udp dport 45832 counter
    }
    chain after {
        type filter hook forward priority 20; policy accept;
        iifname "apps" ip daddr 10.20.2.1 udp dport 45832 counter
    }
}
"""
    subprocess.run([*prefix, '-f', '-'], input=rules, check=True, timeout=5)

    def verify():
        data = subprocess.check_output([*prefix, '-j', 'list', 'table', 'inet', 'qa'], timeout=5)
        counts = {entry['rule']['chain']: expr['counter']['packets']
                  for entry in json.loads(data)['nftables'] if 'rule' in entry
                  for expr in entry['rule']['expr'] if 'counter' in expr}
        require(counts == {'before': 1, 'after': 0}, f'Unexpected forwarding counters {counts}')
        subprocess.run([*prefix, 'delete', 'table', 'inet', 'qa'], check=True, timeout=5)
    return verify


def logout(registry):
    # Match the environment used by the shell's Sign out action.
    child, = registry.profiles.values()
    from karyo_profiles.host_network_policy import DIRECTORY
    policy_name = DIRECTORY / (child.token + '.conf')
    installed = child.host_bus is None
    if installed:
        require(policy_name.is_file(), 'No active workspace bus policy')
    with registry.store.locked():
        require(child.graph.compositor_ready(), 'No captured compositor at logout')
        as_user('env', 'LABWC_PID=' + str(child.graph.pid), 'labwc', '--exit')
    deadline = time.monotonic() + 55
    while registry.profiles:
        registry.poll()
        require(time.monotonic() < deadline, 'Active desktop did not retire')
        if registry.profiles:
            time.sleep(.5)
    require(not registry.journal.snapshot()['profiles'], 'Stale active login receipts')
    require(not Path('/run/systemd/system/user@1003.service.d').exists(), 'Manager policy remained')
    if installed:
        require(not policy_name.exists(), 'Host bus policy remained after logout')
        print('PASS workspace bus policy retired with its login', flush=True)
    print('PASS active login and its manager retired through the registry', flush=True)


def activate(registry, source, neighbor, *, inner_digest=None, outer_digest=None,
             outer_id='org.example.Outer', recovery_tcp=None, direct_plan=False):
    from dataclasses import replace
    from ipaddress import IPv4Address, IPv4Network
    from karyo_profiles.chain_start import ChainLaunch
    from karyo_profiles.model import DesktopSettings
    from karyo_profiles.runtime_policy import ENABLED, POLICY
    from karyo_profiles.runtime_switching import RuntimeSwitcher
    from karyo_profiles.switching import ProviderUnavailable
    from karyo_profiles.vpn_chain import ChainPolicy
    from karyo_profiles.vpn_chain_dns import ChainDNS
    from karyo_profiles.vpn_chain_topology import ChainSubnets

    store = registry.store
    switcher = RuntimeSwitcher(store, registry=registry)
    caller = switcher.accounts.by_uid(source.uid)
    account = switcher.accounts.by_uid(1003)
    policy = ChainPolicy(outer_id, 'org.example.Inner', 'qa-exit')
    nets = ChainSubnets(*(IPv4Network(f'10.20.{n}.0/30') for n in range(1, 4)))
    view = ChainDNS('workspace.test', IPv4Address('198.51.100.4'),
                    (('peer.workspace.test', IPv4Address('192.0.2.9')),))
    plan = ChainLaunch(account, policy, nets, view, (('udp', IPv4Address('198.51.100.5'), 45678),),
                       mark=45678)
    if recovery_tcp is not None:
        address, port = recovery_tcp
        plan = replace(plan, endpoints=(('tcp', IPv4Address(address), port),), mark=None)
    from native_vpn_chain_physical import selected, verify
    plan = replace(plan, physical=selected(), inner_digest=inner_digest, outer_digest=outer_digest)
    with store.locked():
        store.save_settings(account.name, DesktopSettings(
            vpn='chain', vpn_chain=policy, workstation=inner_digest is not None))
        with POLICY.open('x') as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(ENABLED)
    before = registry.journal.snapshot()
    for stale in (None, replace(plan, policy=replace(policy, exit_group='stale'))):
        if stale is not None:
            registry.chain_plans[account.uid] = stale
        try:
            switcher.switch(caller, account.name)
        except ProviderUnavailable:
            require(registry.journal.snapshot() == before and not registry.profiles
                    and switcher.sessions.seat_active() == source.id, 'Mutated the seat before validation')
        else:
            raise AssertionError('Accepted missing or stale gateway inventory')
    print('PASS stored group mismatch refused before gateway creation', flush=True)
    registered = recovery_tcp is not None and inner_digest is not None and outer_digest is not None
    if registered:
        from karyo_profiles.chain_inventory import install
        from karyo_profiles.host_network_policy import LOADER, LOADER_CONTENTS
        if not LOADER.exists():
            with LOADER.open('x') as out:
                out.write(LOADER_CONTENTS)
        with store.locked():
            # Provision the reverse mode and check cold consumption before
            # any app can start. The next choice is made by the actual UID.
            net = IPv4Network('10.20.4.0/30')
            direct = replace(policy, outer_loss='direct-inner-only')
            initial = policy if direct_plan else direct
            if direct_plan:
                policy = direct
                plan = replace(plan, policy=policy, nets=replace(nets, direct=net))
            store.save_settings(account.name, replace(store.settings(account.name),
                                                       vpn_chain=initial, next_outer_loss=policy.outer_loss))
            install(store, replace(plan, physical=None, policy=initial,
                                   nets=nets if direct_plan else replace(nets, direct=net)), direct_link=net)
        require(as_user('karyo-lock', '--entry-check', check=False).returncode == 0,
                'Rebuild the guest lock and shell with the current account policy parser')
        registry.chain_plans.clear()
    else:
        registry.chain_plans[account.uid] = plan
    apps = Path('/usr/share/applications')
    apps.mkdir(exist_ok=True)
    (apps / 'qaorbit.desktop').write_text(
        '[Desktop Entry]\nType=Application\nName=Qaorbit\nExec=/usr/bin/python3 -I /lab/probe.py\n')
    Path('/lab/probe.py').write_text(PROBE + (REQUEST if registered else ''))
    result = switcher.switch(caller, account.name)
    require(result['changed'] and result['starting'], 'Seat was not activated from a cold start')
    if registered:
        loaded = registry.chain_plans[account.uid]
        require(loaded.inventory_digest and replace(loaded, inventory_digest=None) == plan,
                'Cold switch did not reconstruct the installed plan')
        require(loaded.policy == policy and bool(loaded.nets.direct) == direct_plan,
                'Pending choice was not consumed')
        print('PASS cold loss mode', policy.outer_loss, flush=True)
        print('PASS cold launch from root inventory and discovered uplink', flush=True)
    with store.locked():
        child, = registry.profiles.values()
        wait(child.graph.compositor_ready, 'The seat did not start labwc')
        print('PASS cold switch and compositor identity', flush=True)
        wait(lambda: shell(1003), 'No shell on the user bus')
        child.verify_consumers()
        exercise_application(child, child.dns.files.network, neighbor)
        path, _ = child.chain_forwarder.session_path(policy)
        if plan.physical is not None:
            verify(child, path, loaded if registered else plan)
            inspect_login(child, registry)
        return path


def inspect_login(child, registry):
    # Supply the already captured compositor as the caller model. This
    # exercises real namespace descriptors without a second auth flow.
    from types import SimpleNamespace
    from karyo_profiles import network_info
    account = child.manager.account
    login = child.graph.identity.login
    session = (login.id, login.uid, login.name, getattr(login, 'vt', child.graph.vt))
    peer = SimpleNamespace(verify=lambda: account,
                           identity=SimpleNamespace(session=session, pid=child.graph.pid))
    # Software CPU emulation stretches each systemctl invocation. Keep
    # the 30s per-pass limit and leave time for resolver and peer
    # inspection between the two inventory passes.
    saved = network_info.INSPECTION_SECONDS, network_info.INVENTORY_SECONDS
    try:
        network_info.INSPECTION_SECONDS, network_info.INVENTORY_SECONDS = 90, 30
        inspection = network_info.describe(peer, registry, registry.store)
    finally:
        network_info.INSPECTION_SECONDS, network_info.INVENTORY_SECONDS = saved
    expected = list(child.dns.files.network.identity)
    physical = list(child.network.network.identity)
    require(expected != physical and inspection['namespace'] == expected
            and inspection['resolver']['namespace'] == expected
            and inspection['physical_peers'][0]['namespace'] == physical, 'Unexpected inspected network')
    print('PASS inspection distinguished the application network from the physical peer', flush=True)


def exercise_application(child, network, neighbor):
    counters = observe(network)
    # ToggleStart answers on the user bus once the Qt event loop is serving
    # requests. Allow the first frame and keyboard focus to settle under TCG.
    time.sleep(2)
    as_user('karyo-shell', '--start')
    print('PASS Start toggle acknowledged', flush=True)
    as_user('wtype', '-s', '3000', '-d', '210', 'qaorbit', '-s', '3000', '-k', 'Return')
    result = HOME / 'response.json'
    wait(result.is_file, 'Start menu application did not report back')
    if child.host_bus is None:
        bus = os.stat('/run/dbus/system_bus_socket')
        expected_bus = [bus.st_dev, bus.st_ino]
    else:
        expected_bus = list(child.host_bus.scope.socket_identity)
    require(json.loads(result.read_text()) == [1003, list(network.identity),
            expected_bus, '192.0.2.9', 'wayland-0', child.graph.pid],
            'Unexpected desktop application identity or DNS')
    counters()
    check_neighbor(neighbor)
    child.verify_consumers()
    print('PASS active shell and menu application used the guarded network', flush=True)


def revisit(registry, source, neighbor, path):
    from karyo_profiles.runtime_switching import RuntimeSwitcher
    from karyo_profiles.switching import ProviderUnavailable

    child, = registry.profiles.values()
    account = child.manager.account
    sessions, accounts = Sessions(), LocalAccounts()
    primary = accounts.by_uid(source.uid)
    switcher = RuntimeSwitcher(registry.store, registry=registry, accounts=accounts, sessions=sessions)
    original = child.graph.identity
    network = child.dns.files.network
    require(switcher.switch(account, primary.name)['changed'], 'Could not leave the guarded seat')
    require(sessions.seat_active() == source.id, 'Original workspace did not resume')
    with registry.store.locked():
        check_neighbor(neighbor)
        network.owner.controller.application_dns()
    try:
        switcher.switch(primary, account.name)
    except ProviderUnavailable:
        require(sessions.seat_active() == source.id, 'The seat moved despite resolver withdrawal')
    else:
        raise AssertionError('The gateway lost its resolver publication but admitted the seat')
    print('PASS withdrawn resolver prevented a seat switch', flush=True)
    with registry.store.locked():
        child.chain_forwarder.publish(path)
    require(switcher.switch(primary, account.name)['changed'], 'Could not resume the guarded seat')
    require(sessions.seat_active() == original.login.id, 'Changed login on return')
    with registry.store.locked():
        require(child.graph.identity == original and child.graph.compositor_ready(), 'Changed compositor')
        (HOME / 'response.json').unlink()
        exercise_application(child, network, neighbor)
    print('PASS returned to the same guarded session with its original resolver and bus', flush=True)
