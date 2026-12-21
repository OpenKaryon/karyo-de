# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify the inactive PAM child and an application in its actual user manager."""
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import json
import os
import secrets
import signal
import shutil
import socket
import subprocess
import sys
import time
import traceback
from types import SimpleNamespace

from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.dns import DNSSeed
from karyo_profiles.graphical import GraphicalPending
from karyo_profiles.journal import RuntimeJournal
from karyo_profiles.journal_chain import JournalChainNetwork
from karyo_profiles.journal_dns import JournalDNS
from karyo_profiles.journal_forwarder import JournalForwarder
from karyo_profiles.journal_session import JournalSession, SessionRegistry
from karyo_profiles.networks import create_network
from karyo_profiles.storage import ConfigStore
from karyo_profiles.user_manager import ManagerPending
from karyo_profiles.vpn_chain import ChainPolicy
from karyo_profiles.vpn_chain_dns import ChainDNS
from karyo_profiles.vpn_chain_topology import ChainSubnets
from native_vpn_chain_services import query, require


def hub():
    return 'karyo_test_hub=1' in Path('/proc/cmdline').read_text().split()


def install():
    require('karyo_chain_test=disposable' in Path('/proc/cmdline').read_text().split()
            and Path('/proc/1/comm').read_text().strip() == 'systemd' and os.getuid() == 0
            and (hub() or socket.if_nameindex() == [(1, 'lo')]) and Path('/lab/main.py').samefile(__file__)
            and Path('/dev/tty0').is_char_device(), 'Requires the isolated guest with virtual consoles')
    if hub():
        from native_vpn_chain_physical import setup
        require(sys.argv[1:] == ['--desktop'], 'Hub requires a desktop')
        setup()
    directory = Path('/usr/libexec/karyo')
    desktop = sys.argv[1:] == ['--desktop']
    directory.mkdir(parents=True, exist_ok=desktop)
    shutil.copytree('karyo_profiles', directory / 'profiles/karyo_profiles')
    for target in (directory / 'profile-session-entry', directory / 'profile-session-wait',
                   Path('/usr/bin/karyo-session'), Path('/etc/pam.d/karyo-desktop')):
        if desktop and target.name == 'karyo-session':
            require(target.read_bytes() == Path(target.name).read_bytes(), 'Stale session in desktop image')
            continue
        require(not target.exists(), 'Refuse an existing installation')
        shutil.copyfile(target.name, target)
        target.chmod(0o644 if target.name == 'karyo-desktop' else 0o755)
    # This account exists only in anonymous guest memory. Never print its password.
    subprocess.run(['/usr/sbin/chpasswd'], input=b'qauser:' + secrets.token_hex(32).encode() + b'\n',
                   check=True, timeout=15)
    print('PASS native login entry installed in the diskless guest', flush=True)


def exercise(store, journal, channel=None):
    account = LocalAccounts().by_uid(1003)
    from karyo_profiles.model import DesktopSettings
    policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit')
    store.save_settings(account.name, DesktopSettings(vpn='chain', vpn_chain=policy))
    # Inactive waiter tests do not require a second graphical login.
    token = journal.begin(account, SimpleNamespace(id='qa1', name='owner', uid=1002, vt=2))
    lease = JournalChainNetwork._create(journal, store, account, token, None)
    nets = ChainSubnets(*(IPv4Network(f'10.20.{n}.0/30') for n in range(1, 4)))
    endpoints = (('udp', IPv4Address(lease.network.spec.host), 45678),)
    from dataclasses import replace
    before = journal.record(token)
    try:
        lease.attach(replace(policy, exit_group='stale'), nets, endpoints, mark=45678)
    except PermissionError:
        require(before == journal.record(token), 'Unexpected gateway mutation')
    else:
        raise AssertionError('Accepted the wrong exit group')
    print('PASS stored group mismatch refused before gateway creation', flush=True)
    controller, path = lease.attach(policy, nets, endpoints, mark=45678)
    dns = JournalDNS.start(journal, lease, DNSSeed(None, ()), service_view='chain-applications')
    dns.start_transports()
    view = ChainDNS('workspace.test', IPv4Address('198.51.100.4'),
                    (('peer.workspace.test', IPv4Address('192.0.2.9')),))
    forwarder = JournalForwarder.start(journal, dns, view)
    forwarder.publish(path)
    controller.renew(path)
    child = JournalSession.start(journal, dns, host_bus=True, chain_forwarder=forwarder)
    child.verify_consumers()
    require(child.graph.waiting() and not child.graph.entered, 'PAM child started unexpectedly')
    query(child.host_bus.scope, dns.files.network, '192.0.2.9', user_unit=True)
    require(child.graph.waiting(), 'The inactive login did not remain in the waiter')
    print('PASS PAM child and manager inherited private application network and bus', flush=True)
    if channel is not None:
        channel.sendall(token.encode('ascii'))
        signal.pause()
        raise RuntimeError('Unexpected controller wakeup')
    deadline = time.monotonic() + 35
    while True:
        try:
            child.close()
            break
        except (GraphicalPending, ManagerPending):
            if time.monotonic() > deadline:
                raise
            time.sleep(.5)
    forwarder.close()
    dns.close()
    lease.detach()
    lease.close()
    child.release_handles()
    require(not journal.snapshot()['profiles'], 'Stale login receipts')
    print('PASS natural manager exit and cleanup after inactive PAM login', flush=True)


def crash(store):
    parent, channel = socket.socketpair(type=socket.SOCK_SEQPACKET)
    pid = os.fork()
    if pid == 0:
        parent.close()
        try:
            with RuntimeJournal() as journal, store.locked():
                exercise(store, journal, channel)
        except BaseException:
            traceback.print_exc()
        os._exit(1)
    channel.close()
    try:
        parent.settimeout(85)
        token = parent.recv(64).decode('ascii')
        require(len(token) == 32, 'No acknowledged inactive login')
    finally:
        parent.close()
        os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
    require(os.waitstatus_to_exitcode(status) == -signal.SIGKILL, 'Owner did not exit')
    with RuntimeJournal() as journal:
        before = journal.snapshot()
        record = journal.record(token)
        graph = record['session']['graphical']
        require(not graph['entered'] and graph['login']['service'] == 'karyo-desktop',
                'Missing inactive PAM login')
        registry = SessionRegistry(journal, store).restore()
        require(registry.deferred == {token} and not registry.profiles and before == journal.snapshot(),
                'The recovery pass adopted or discarded an active login')
        require(Path('/proc', str(graph['pid'])).exists(), 'Waiter ended before quarantine')
        link = json.loads(subprocess.check_output(
            ['ip', '-n', 'karyo-' + token + '-apps', '-j', 'link', 'show', 'eth0']))[0]
        require('UP' not in link['flags'], 'The application link stayed active')
        print('PASS controller loss isolated the waiting PAM child', flush=True)
        # Let the installed waiter and logind expire naturally. No forced
        # termination of the session or its per-user service is needed.
        deadline = time.monotonic() + 100
        while registry.deferred:
            require(time.monotonic() < deadline, 'The isolated login did not retire')
            time.sleep(3)
            registry.poll()
        require(not journal.snapshot()['profiles'], 'Stale inactive login after timeout')
        require(not Path('/run/systemd/system/user@1003.service.d').exists(), 'Manager policy remained')
        print('PASS timed-out PAM login and its manager retired after owner loss', flush=True)


def main():
    install()
    store = ConfigStore()
    with store.locked():
        neighbor = create_network(store, 1002)
    if sys.argv[1:] == ['--crash']:
        crash(store)
    elif sys.argv[1:] == ['--desktop']:
        from native_vpn_chain_desktop import activate, login, logout, revisit
        with RuntimeJournal() as journal, login(store, neighbor) as source:
            registry = SessionRegistry(journal, store)
            path = activate(registry, source, neighbor)
            revisit(registry, source, neighbor, path)
            logout(registry)
    else:
        with RuntimeJournal() as journal, store.locked():
            exercise(store, journal)
    with store.locked():
        neighbor.verify()
        neighbor.close()
    if hub():
        from native_vpn_chain_physical import cleanup
        cleanup()
    require(not list(Path('/run/netns').iterdir()), 'Leftover login network')
    print('PASS neighbor and namespace cleanup', flush=True)


if __name__ == '__main__':
    main()
