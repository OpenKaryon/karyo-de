# SPDX-License-Identifier: GPL-3.0-or-later
"""Crash and reopen the real journal in an offline, diskless test guest.

Account and seat inventory are synthetic. Namespace creation, permits, process
termination, busy-domain retention and journal recovery use the native kernel.
"""
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import time
import traceback
from types import SimpleNamespace

from karyo_profiles.credentials import LocalAccount
from karyo_profiles.journal import JournalRetained, RuntimeJournal
from karyo_profiles.journal_chain import JournalChainNetwork
from karyo_profiles.journal_dns import recover_profiles
from karyo_profiles.logind import Session
from karyo_profiles.networks import NetworkSpec
from karyo_profiles.networks import NetworkError, create_network
from karyo_profiles.storage import ConfigStore
from karyo_profiles.vpn_chain import ChainPolicy
from karyo_profiles.vpn_chain_topology import ChainSubnets


MAIN = LocalAccount('primary', 1001, 1001, '/home/primary', '/bin/bash')
CHILD = LocalAccount('secondary', 1003, 1003, '/home/secondary', '/bin/bash')
SOURCE = Session('c1', 'primary', 1001, 8, True)
ACCOUNTS = SimpleNamespace(by_uid={MAIN.uid: MAIN, CHILD.uid: CHILD}.__getitem__,
                           expiry_day=lambda name: None, password_hash=lambda name: 'test')
SESSIONS = SimpleNamespace(get=lambda name: SOURCE, owners=lambda uid: ())


def _controller(store, channel, port, interrupt, prior):
    with RuntimeJournal() as journal, store.locked():
        from karyo_profiles.model import DesktopSettings
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit', 'direct-inner-only')
        store.save_settings(CHILD.name, DesktopSettings(vpn='chain', vpn_chain=policy))
        lease = JournalChainNetwork.start(journal, store, CHILD, SOURCE, accounts=ACCOUNTS, sessions=SESSIONS)
        nets = ChainSubnets(*(IPv4Network(f'10.20.{n}.0/30') for n in range(1, 5)))
        target = lease.network.spec.host
        owner, path = lease.attach(policy, nets, (('udp', IPv4Address(target), port),), mark=45678)
        owner.renew(path)
        if interrupt:
            # This process has a fresh runtime journal and namespace. A
            # pending remote mutation still excludes even fresh discovery.
            try:
                owner.begin_exit_change(path)
            except ValueError:
                pass
            else:
                raise RuntimeError('Restart forgot the pending exit edit')
            edit = owner.recover_exit_edit(path)
            if edit.operation != prior:
                raise RuntimeError('Restart did not recover the same operation')
            # Simulate the exclusive writer completing reconciliation.
            owner.finish_exit_edit(edit)
            owner.begin_exit_change(path)
            print('PASS pending exit edit survived owner death and journal recovery', flush=True)
            lease.network.retire()
            record = journal.record(lease.token)
            journal.change(record, dict(record, vpn_chain=dict(record['vpn_chain'], pending='remove')))
            lease.network._ip('netns', 'delete', lease.network.domains['apps'].name)
        else:
            edit = owner.prepare_exit_edit(path)
        channel.sendall((lease.token + edit.operation).encode('ascii'))
        while True:
            if not interrupt:
                owner.renew(path)
            time.sleep(.5)


def _scenario(lab, store, interrupt, prior):
    with socket.socket(type=socket.SOCK_DGRAM) as receiver:
        receiver.bind(('0.0.0.0', 0))
        receiver.settimeout(.75)
        control, ready = socket.socketpair(type=socket.SOCK_SEQPACKET)
        child = os.fork()
        if child == 0:
            control.close()
            try:
                _controller(store, ready, receiver.getsockname()[1], interrupt, prior)
            except BaseException:
                traceback.print_exc()
            os._exit(1)
        ready.close()
        try:
            control.settimeout(45)
            receipt = control.recv(65).decode('ascii')
            lab.check(len(receipt) == 64, 'No acknowledged workspace edit')
            token, operation = receipt[:32], receipt[32:]
            name = 'karyo-' + token
            if not interrupt:
                with lab.namespace(name + '-outer'), socket.socket(type=socket.SOCK_DGRAM) as sender:
                    sender.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 45678)
                    profile = NetworkSpec(CHILD.uid, token)
                    target = (profile.host, receiver.getsockname()[1])
                    nonce = os.urandom(96)
                    sender.sendto(nonce, target)
                    packet, source = receiver.recvfrom(1024)
                    lab.check(packet == nonce and source[0] == profile.guest, 'No live recovery flow')
        finally:
            control.close()
            os.kill(child, signal.SIGKILL)
            _, status = os.waitpid(child, 0)
        lab.check(os.waitstatus_to_exitcode(status) == -signal.SIGKILL, 'Owner was not killed')

        if not interrupt:
            with lab.namespace(name + '-apps'):
                consumer = subprocess.Popen(['/usr/bin/sleep', '45'])
            try:
                with RuntimeJournal() as journal:
                    try:
                        recover_profiles(journal, store, accounts=ACCOUNTS, sessions=SESSIONS)
                    except (NetworkError, JournalRetained):
                        pass
                    else:
                        raise RuntimeError('Recovered despite a busy application domain')
                    lab.check(consumer.poll() is None, 'Recovery terminated a consumer')
                    state = journal.record(token)
                    lab.check(state['vpn_chain']['pending'] == 'remove', 'Missing removal receipt')
                    for domain, device in ((name + '-apps', 'eth0'), (name, 'outer'), (name, 'service')):
                        row = json.loads(lab.run('ip', '-n', domain, '-j', 'link', 'show', 'dev', device))[0]
                        lab.check('UP' not in row['flags'], 'Recovery left a gateway path open')
                    with lab.namespace(name + '-outer'), socket.socket(type=socket.SOCK_DGRAM) as retry:
                        retry.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 45678)
                        try:
                            retry.sendto(b'retired', target)
                        except PermissionError:
                            pass
                    try:
                        receiver.recvfrom(1024)
                    except TimeoutError:
                        pass
                    else:
                        raise RuntimeError('Reopened journal granted stale network access')
            finally:
                consumer.terminate()
                consumer.wait(3)
        else:
            # The removed name can be claimed before the old owner restarts.
            replacement = name + '-apps'
            lab.run('ip', 'netns', 'add', replacement)
            try:
                lab.run('ip', '-n', replacement, 'link', 'set', 'lo', 'up')
                identity = os.stat('/run/netns/' + replacement)
                with RuntimeJournal() as journal:
                    before = journal.snapshot()
                    try:
                        recover_profiles(journal, store, accounts=ACCOUNTS, sessions=SESSIONS)
                    except JournalRetained:
                        pass
                    else:
                        raise RuntimeError('An unrelated workspace was accepted')
                    lab.check(before == journal.snapshot(), 'Recovery changed the retained journal')
                lab.check(os.path.samestat(identity, os.stat('/run/netns/' + replacement)),
                          'Recovery removed a new namespace')
                row = json.loads(lab.run('ip', '-n', replacement, '-j', 'link', 'show', 'dev', 'lo'))[0]
                lab.check('UP' in row['flags'], 'Recovery modified an unrelated domain')
                print('PASS journal retained a reused name without adoption', flush=True)
            finally:
                lab.run('ip', 'netns', 'delete', replacement)
        with RuntimeJournal() as journal:
            recover_profiles(journal, store, accounts=ACCOUNTS, sessions=SESSIONS)
            lab.check(not journal.snapshot()['profiles'], 'Stale receipt after recovery')
        return operation


def exercise(lab):
    lab.check('karyo_chain_test=disposable' in Path('/proc/cmdline').read_text().split()
              and os.geteuid() == 0 and not lab.run('ip', 'netns', 'list'), 'Only use the offline lab')
    store = ConfigStore(configuration=Path('/etc/qa-config'))
    store.configuration.mkdir()
    (store.configuration / 'desktops.conf').write_text('primary secondary\n')
    with store.locked():
        neighbor = create_network(store, 1002)
    prior = None
    for partial in (False, True):
        prior = _scenario(lab, store, partial, prior)
        with store.locked():
            neighbor.verify()
        lab.check(len(lab.run('ip', 'netns', 'list').splitlines()) == 1, 'Unexpected domain after recovery')
        print('PASS owner SIGKILL and ' + ('partial teardown recovery' if partial else 'busy gateway recovery'),
              flush=True)
    with store.locked():
        neighbor.close()
