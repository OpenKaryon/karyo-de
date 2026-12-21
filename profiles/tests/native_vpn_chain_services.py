# SPDX-License-Identifier: GPL-3.0-or-later
"""Run only in the diskless systemd guest created by run_vpn_chain_vm.py."""
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import json
import os
import signal
import socket
import subprocess
import traceback
from types import SimpleNamespace
import uuid

from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.dns import DNSSeed, ResolverFiles
from karyo_profiles.journal import JournalRetained, RuntimeJournal
from karyo_profiles.journal_chain import JournalChainNetwork
from karyo_profiles.journal_dns import JournalDNS, recover_profiles
from karyo_profiles.journal_host_bus import JournalHostBus
from karyo_profiles.journal_session import verify_namespace_consumers
from karyo_profiles.journal_forwarder import JournalForwarder
from karyo_profiles.host_bus import HostBusScope
from karyo_profiles.networks import NetworkSpec, create_network
from karyo_profiles.services import ResolverServices
from karyo_profiles.storage import ConfigStore
from karyo_profiles.user_manager import UserManagerScope
from karyo_profiles.vpn_chain import ChainPolicy
from karyo_profiles.vpn_chain_dns import ChainDNS
from karyo_profiles.vpn_chain_forwarder import ForwarderUnit
from karyo_profiles.vpn_chain_topology import ChainSubnets
from karyo_profiles.vpn_chain_uplink import ApplicationNetwork, ChainUplink


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def query(proxy, network, expected, *, user_unit=False):
    code = """
import os, socket, sys
info = os.stat('/proc/self/ns/net')
if os.getuid() != 1003 or (info.st_dev, info.st_ino) != tuple(map(int, sys.argv[1:3])):
    raise RuntimeError('Unexpected process identity')
bus = os.stat('/run/dbus/system_bus_socket')
if (bus.st_dev, bus.st_ino) != tuple(map(int, sys.argv[3:])):
    raise RuntimeError('Unexpected system bus socket')
with open('/etc/resolv.conf') as stream:
    servers = [line.split()[1] for line in stream if line.startswith('nameserver ')]
if servers != ['127.0.0.53']:
    raise RuntimeError('Expected only the private resolver stub')
try:
    records = socket.getaddrinfo('peer.workspace.test.', 1234, socket.AF_INET)
except socket.gaierror:
    print('unavailable')
else:
    print(','.join(sorted({row[4][0] for row in records})))
"""
    if user_unit:
        # Use the manager's inherited scope without passing any mount or
        # network options to this process or its transient application.
        command = ['setpriv', '--reuid=1003', '--regid=1003', '--clear-groups',
                   'env', 'HOME=/home/qauser', 'XDG_RUNTIME_DIR=/run/user/1003',
                   'DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1003/bus',
                   'systemd-run', '--user']
    else:
        command = ['systemd-run', '--uid=1003', '--gid=1003',
                   *('--property=' + v for v in proxy.client_properties())]
    command.extend(['--quiet', '--collect', '--wait', '--pipe', '--',
                    '/usr/bin/python3', '-B', '-c', code,
                    *map(str, network.identity), *map(str, proxy.socket_identity)])
    result = subprocess.run(command, check=True, stdout=subprocess.PIPE, timeout=30)
    require(result.stdout.strip() == expected.encode('ascii'),
            'Unexpected response from the private peer zone')


def exercise(network):
    files = ResolverFiles(network, DNSSeed(None, ()), service_view='chain-applications').create()
    services = ResolverServices(files).start()
    manager = UserManagerScope(files, host_bus=True).prepare()
    proxy = HostBusScope(SimpleNamespace(files=files, services=services)).start()
    proxy.verify()
    print('PASS private resolver and host proxy running', flush=True)
    # Only the disposable guest owns this test user's login lifetime.
    subprocess.run(['systemctl', 'start', manager.name], check=True, timeout=30)
    info = manager.info()
    manager.verify_policy(info)
    observed = os.stat('/proc/' + info['MainPID'] + '/ns/net')
    require((observed.st_dev, observed.st_ino) == network.identity, 'Unexpected manager network')
    with_zone(proxy, network, '192.0.2.7', user_unit=True)
    query(proxy, network, 'unavailable', user_unit=True)
    print('PASS stopping the forwarder invalidated the previous answer', flush=True)
    with_zone(proxy, network, '192.0.2.8', user_unit=True)
    subprocess.run(['systemctl', 'stop', manager.name, 'user-runtime-dir@1003.service'], check=True, timeout=30)
    proxy.close()
    manager.close()
    print('PASS native user manager inherited the application network and retired', flush=True)
    services.close()
    files.close()


def with_zone(proxy, network, address, *, user_unit=False):
    view = ChainDNS('workspace.test', IPv4Address('198.51.100.4'),
                    (('peer.workspace.test', IPv4Address(address)),))
    forwarder = ForwarderUnit(proxy.files).launch(view)
    try:
        forwarder.ready()
        require(not list(network.store.runtime.glob('zone-*')), 'Temporary zone input not released')
        query(proxy, network, address, user_unit=user_unit)
        print('PASS ordinary client reached the private peer zone through the stub', flush=True)
    finally:
        forwarder.close()


def service_owner(store, channel, accounts, sessions, policy, nets):
    account = accounts.by_uid(1003)
    with RuntimeJournal() as journal, store.locked():
        lease = JournalChainNetwork.prepare_main(journal, store, account, accounts=accounts, sessions=sessions)
        target = IPv4Address(lease.network.spec.host)
        controller, path = lease.attach(policy, nets, (('udp', target, 45678),), mark=45678)
        dns = JournalDNS.start(journal, lease, DNSSeed(None, ()), service_view='chain-applications')
        proxy = JournalHostBus.start(journal, dns)
        proxy.verify()
        view = ChainDNS('workspace.test', IPv4Address('198.51.100.4'),
                        (('peer.workspace.test', IPv4Address('192.0.2.9')),))
        forwarder = JournalForwarder.start(journal, dns, view)
        forwarder.publish(path)
        require(forwarder._live(), 'Lost the acknowledged DNS listeners')
        controller.renew(path)
        query(proxy.scope, dns.files.network, '192.0.2.9')
        forwarder.close()
        require(not forwarder._live(), 'A closed DNS unit still granted readiness')
        replacement = JournalForwarder.start(journal, dns, view)
        replacement.publish(path)
        try:
            forwarder.close()
        except JournalRetained:
            pass
        else:
            raise RuntimeError('A stale receipt closed the new DNS unit')
        replacement.verify()
        scope = SimpleNamespace(network=lease, dns=dns, host_bus=proxy, provider=None,
                                chain_forwarder=replacement)
        verify_namespace_consumers(scope, (), dns.services.verify)
        consumer = spawn_consumer(dns.files.network.name)
        try:
            require(consumer.stdout.readline().strip() == b'ready', 'No test application')
            try:
                verify_namespace_consumers(scope, (), dns.services.verify)
            except JournalRetained as error:
                require('outside captured session scopes' in str(error), 'Unrelated inspection error')
            else:
                raise RuntimeError('Application process was missed in the consumer domain')
        finally:
            consumer.terminate()
            consumer.wait(5)
            consumer.stdout.close()
        verify_namespace_consumers(scope, (), dns.services.verify)
        print('PASS application inventory followed the consumer namespace', flush=True)
        require('workspace.test' not in json.dumps(journal.snapshot()), 'Peer inventory in journal')
        print('PASS journaled forwarder with private TCP and UDP listeners', flush=True)
        channel.sendall(lease.token.encode('ascii'))
        signal.pause()


def spawn_consumer(name):
    return subprocess.Popen(['nsenter', '--net=/run/netns/' + name, '--', 'setpriv',
                             '--reuid=1003', '--regid=1003', '--clear-groups',
                             'python3', '-B', '-c', 'import time;print("ready",flush=True);time.sleep(60)'],
                            stdout=subprocess.PIPE)


def crash(store, policy, nets):
    # The fixture has no login or password database for the disposable user.
    accounts = SimpleNamespace(by_uid=LocalAccounts().by_uid, expiry_day=lambda name: None,
                               password_hash=lambda name: 'test')
    sessions = SimpleNamespace(owners=lambda uid: ())
    parent, channel = socket.socketpair(type=socket.SOCK_SEQPACKET)
    pid = os.fork()
    if pid == 0:
        parent.close()
        try:
            service_owner(store, channel, accounts, sessions, policy, nets)
        except BaseException:
            traceback.print_exc()
        os._exit(1)
    channel.close()
    try:
        parent.settimeout(65)
        token = parent.recv(64).decode('ascii')
        require(len(token) == 32, 'No service owner receipt')
    finally:
        parent.close()
        os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
    require(os.waitstatus_to_exitcode(status) == -signal.SIGKILL, 'Owner was not killed')

    name = 'karyo-' + token + '-apps'
    with RuntimeJournal() as journal:
        before = journal.snapshot()
        record = journal.record(token)
        units = [record['dns']['bus'], record['dns']['resolver'], record['host_bus']['unit'],
                 record['chain_dns']['unit']]
        require(before['schema'] == 26, 'Missing service recovery schema')
        consumer = spawn_consumer(name)
        try:
            require(consumer.stdout.readline().strip() == b'ready', 'No application')
            try:
                recover_profiles(journal, store, accounts=accounts, sessions=sessions)
            except JournalRetained:
                pass
            else:
                raise RuntimeError('Live application was ignored')
            require(consumer.poll() is None and journal.snapshot() == before, 'Busy workspace was discarded')
            row = json.loads(subprocess.check_output(['ip', '-n', name, '-j', 'link', 'show', 'eth0']))[0]
            require('UP' not in row['flags'], 'Busy workspace retained its upstream')
            for unit in units:
                require(Path('/proc', str(unit['pid'])).exists(), 'Service stopped under a live application')
        finally:
            consumer.terminate()
            consumer.wait(5)
            consumer.stdout.close()
        recover_profiles(journal, store, accounts=accounts, sessions=sessions)
        require(not journal.snapshot()['profiles'], 'Stale service receipt')
        for unit in units:
            require(not Path('/proc', str(unit['pid'])).exists(), 'Service survived recovery')
        print('PASS owner loss isolated the busy app and recovered its private DNS and proxy', flush=True)


def main():
    require('karyo_chain_test=disposable' in Path('/proc/cmdline').read_text().split()
            and Path('/proc/1/comm').read_text().strip() == 'systemd' and os.getuid() == 0,
            'Requires a disposable systemd guest')
    store = ConfigStore()
    with store.locked():
        neighbor = create_network(store, 1002)
        link = ChainUplink(store, NetworkSpec(1003, uuid.uuid4().hex)).create()
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit', 'direct-inner-only')
        nets = ChainSubnets(*(IPv4Network(f'10.20.{n}.0/30') for n in range(1, 5)))
        link.attach(policy, nets, (('udp', IPv4Address(link.spec.host), 45678),), mark=45678)
        exercise(ApplicationNetwork(link))
        link.detach()
        link.close()
        neighbor.verify()
    crash(store, policy, nets)
    with store.locked():
        neighbor.verify()
        neighbor.close()
    require(not list(Path('/run/netns').iterdir()), 'Leftover workspace networks')
    print('PASS all owned services stopped and neighbor preserved', flush=True)


if __name__ == '__main__':
    main()
