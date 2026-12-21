# SPDX-License-Identifier: GPL-3.0-or-later
"""Run only in the diskless systemd guest created by run_vpn_chain_vm.py."""
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import json
import os
import signal
import socket
import subprocess
import time
import traceback
from types import SimpleNamespace
import uuid

from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.dns import DNSSeed, ResolverFiles
from karyo_profiles.journal import JournalRetained, RuntimeJournal
from karyo_profiles.journal_chain import JournalChainNetwork
from karyo_profiles.journal_dns import JournalDNS, recover_profiles
from karyo_profiles.journal_host_bus import JournalHostBus
from karyo_profiles.journal_session import JournalSession, SessionRegistry, verify_namespace_consumers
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


def transport_views(network):
    from karyo_profiles.vpn_chain_uplink import TransportNetwork

    result = []
    for role in ('outer', 'inner'):
        target = TransportNetwork(network.owner, role)
        files = ResolverFiles(target, DNSSeed(None, ()), service_view='chain-' + role).create()
        services = ResolverServices(files).start()
        services.verify()
        plan = files.plan
        require(Path('/proc', str(services.resolver.identity.pid), 'ns/net').samefile(target.path),
                'Unexpected transport resolver network')
        ordinary = ['setpriv', '--reuid=1003', '--regid=1003', '--clear-groups']
        check = subprocess.run([*ordinary, 'test', '-x', plan.runtime_paths[0]], timeout=5)
        require(check.returncode == 1, 'Application could traverse the transport resolver directory')
        ping = subprocess.run([*ordinary, 'busctl', '--address=' + plan.bus_address, '--timeout=2s',
                               'call', 'org.freedesktop.DBus', '/org/freedesktop/DBus',
                               'org.freedesktop.DBus.Peer', 'Ping'], stderr=subprocess.DEVNULL, timeout=6)
        require(ping.returncode != 0, 'Application was admitted to a transport bus')
        result.append(services)
    return result


def compare_dns(transports, applications):
    scopes = [*transports, applications]
    for key in (lambda s: s.files.plan.runtime_name, lambda s: s.files.plan.bus_address,
                lambda s: s.files.plan.config, lambda s: s.files.network.identity,
                lambda s: s.resolver.identity.pid, lambda s: s.bus.identity.pid):
        require(len({key(scope) for scope in scopes}) == 3, 'Unexpected shared DNS resource')

    def servers(scope):
        reply = subprocess.check_output(['busctl', '--address=' + scope.files.plan.bus_address,
                '--json=short', '--timeout=2s', 'get-property', 'org.freedesktop.resolve1',
                '/org/freedesktop/resolve1', 'org.freedesktop.resolve1.Manager', 'DNS'], timeout=5)
        return json.loads(reply)['data']

    require(not any(servers(s) for s in transports), 'Transport inherited DNS')
    before = servers(applications)
    require(before, 'Expected application forwarder')
    for index, scope in enumerate(transports):
        device = 'eth0' if index == 0 else 'outer'
        rows = subprocess.check_output(['ip', '-n', scope.files.network.name, '-j', 'link', 'show', device])
        iface = str(json.loads(rows)[0]['ifindex'])
        command = ['busctl', '--address=' + scope.files.plan.bus_address, '--timeout=3s',
                   'call', 'org.freedesktop.resolve1', '/org/freedesktop/resolve1',
                   'org.freedesktop.resolve1.Manager']
        subprocess.run([*command, 'SetLinkDNS', 'ia(iay)', iface, '1', '2', '4', '192', '0', '2', '9'],
                       check=True, timeout=6)
        require(servers(scope) and not servers(transports[1 - index]) and servers(applications) == before,
                'Transport link settings changed another resolver')
        subprocess.run([*command, 'RevertLink', 'i', iface], check=True, timeout=6)
        require(not servers(scope), 'Transport DNS did not revert')
    print('PASS independent transport resolver updates, private buses and application view', flush=True)


def exercise(network):
    transports = transport_views(network)
    files = ResolverFiles(network, DNSSeed(None, ()), service_view='chain-applications').create()
    services = ResolverServices(files).start()
    compare_dns(transports, services)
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
    for service in reversed(transports):
        service.verify()
        service.close()
        service.files.close()
    print('PASS both transport views retired after application logout', flush=True)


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


def activation_probe(dns, proxy):
    """Observe the sender and descriptor on a guest-only fixture endpoint."""
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib
    from karyo_profiles.chain_activation import NAME, PATH
    from karyo_profiles.chain_caller import OuterClientUnit
    from karyo_profiles.worker_origin import WorkerOrigin, node
    from karyo_profiles.worker_wire import sealed_record

    activation = dns.activation
    activation.verify()
    outer = dns.transports['outer']
    bus_path = activation.unit.socket
    # The same UID in the application network sees its original filtered
    # bus and cannot connect through the root-only activation directory.
    ordinary = ['systemd-run', '--quiet', '--collect', '--wait', '--pipe',
                '--uid=1003', '--gid=1003']
    denied = """
import os, socket, sys
assert os.getuid() == 1003
a = os.stat('/run/dbus/system_bus_socket')
assert (a.st_dev, a.st_ino) == tuple(map(int, sys.argv[2:]))
with socket.socket(socket.AF_UNIX) as s:
    try:
        s.connect(sys.argv[1])
    except PermissionError:
        sys.exit(0)
    sys.exit(1)
"""
    subprocess.run([*ordinary, *('--property=' + v for v in proxy.client_properties()),
                    '--', '/usr/bin/python3', '-I', '-B', '-c', denied, str(bus_path),
                    *map(str, proxy.socket_identity)], check=True, timeout=12)

    DBusGMainLoop(set_as_default=True)
    bus = dbus.bus.BusConnection(activation.unit.address)
    lookup = dbus.bus.BusConnection(activation.unit.address)
    require(bus.request_name(NAME, dbus.bus.NAME_FLAG_DO_NOT_QUEUE) == dbus.bus.REQUEST_NAME_REPLY_PRIMARY_OWNER,
            'Activation service name is already in use')
    seen, refused, acknowledged = [], [], []
    unit = OuterClientUnit(activation, '/usr/bin/python3')
    request_id = uuid.uuid4().hex

    class Fixture(dbus.service.Object):
        @dbus.service.method(NAME, in_signature='ss', out_signature='h', sender_keyword='sender')
        def Activate(self, declaration, request, sender=None):
            origin = WorkerOrigin(lookup, str(sender))
            try:
                try:
                    peer = unit.check_sender(origin)
                except PermissionError:
                    observed = origin.verify()
                    require(observed.pid != unit.identity.pid and observed.cgroup == unit.caller.cgroup,
                            'Unexpected activation refusal')
                    refused.append(observed.pid)
                    raise dbus.exceptions.DBusException('Wrong process', name=NAME + '.Error.Origin')

                require(peer.uid == 1003 and peer.network == outer.files.network.identity
                        and node(f'/proc/{peer.pid}/root/run/systemd/resolve') ==
                        node(outer.files.plan.runtime_paths[0])
                        and node(f'/proc/{peer.pid}/root/run/dbus/system_bus_socket') == node(bus_path),
                        'Activation caller did not originate in the outer service view')
                seen.append(peer.pid)
                fd = sealed_record({'caller': peer.pid, 'request': str(request)})
                try:
                    return dbus.types.UnixFd(fd)
                finally:
                    os.close(fd)
            finally:
                origin.close()

        @dbus.service.method(NAME, in_signature='s', out_signature='', sender_keyword='sender')
        def Cancel(self, request, sender=None):
            origin = WorkerOrigin(lookup, str(sender))
            try:
                require(unit.check_sender(origin).pid == unit.identity.pid and str(request) == request_id,
                        'Unexpected acknowledgement')
                acknowledged.append(str(request))
            finally:
                origin.close()

    service = Fixture(bus, PATH)
    client = """
import dbus, json, os, signal, subprocess, sys
name, path, request = sys.argv[1:4]
child = len(sys.argv) == 5
if not child:
    subprocess.run([sys.executable, '-I', '-B', *sys.argv, 'child'], check=True, timeout=30)
bus = dbus.SystemBus()
owner = bus.get_name_owner(name)
assert bus.get_unix_user(owner) == 0
assert not bus.name_has_owner('org.freedesktop.resolve1')
remote = dbus.Interface(bus.get_object(owner, path, introspect=False), name)
try:
    fd = remote.Activate('org.example.Fixture', request, timeout=24).take()
except dbus.exceptions.DBusException as error:
    assert child and error.get_dbus_name() == name + '.Error.Origin', error
    sys.exit(0)
assert not child
with os.fdopen(fd, 'rb') as stream:
    assert json.load(stream) == {'caller': os.getpid(), 'request': request}
remote.Cancel(request, timeout=24)
signal.pause()
"""
    script = Path('/usr/lib/qa-outer-client.py')
    with script.open('x') as out:
        out.write(client)
    script.chmod(0o644)
    try:
        unit.launch(('-I', '-B', str(script), NAME, PATH, request_id))
        deadline = time.monotonic() + 40
        while not acknowledged and not unit.process.exited(unit.pidfd) and time.monotonic() < deadline:
            GLib.MainContext.default().iteration(False)
            time.sleep(.01)
        require(acknowledged == [request_id] and seen == [unit.identity.pid] and len(refused) == 1,
                'Activation did not bind the exact client process')
        unit.close()
        require(not unit.cgroup_pids(), 'Client survived unit retirement')
        print('PASS only the main client process could activate from its shared service view', flush=True)
    finally:
        service.remove_from_connection()
        bus.release_name(NAME)
        lookup.close()
        bus.close()
    activation.verify()
    print('PASS direct outer caller and sealed reply isolated from the application bus', flush=True)


def service_owner(store, channel, accounts, sessions, policy, nets):
    account = accounts.by_uid(1003)
    with RuntimeJournal() as journal, store.locked():
        lease = JournalChainNetwork.prepare_main(journal, store, account, accounts=accounts, sessions=sessions)
        target = IPv4Address(lease.network.spec.host)
        controller, path = lease.attach(policy, nets, (('udp', target, 45678),), mark=45678)
        dns = JournalDNS.start(journal, lease, DNSSeed(None, ()), service_view='chain-applications')
        dns.start_transports()
        dns.start_activation()
        dns.verify_transports()
        proxy = JournalHostBus.start(journal, dns)
        proxy.verify()
        activation_probe(dns, proxy.scope)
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


def prepared_child(store, channel, accounts, sessions, policy, nets):
    # Synthetic source login only. No PAM session is created for the child.
    source = SimpleNamespace(id='qa1', name='owner', uid=1002, vt=2)
    account = accounts.by_uid(1003)
    with RuntimeJournal() as journal, store.locked():
        token = journal.begin(account, source)
        lease = JournalChainNetwork._create(journal, store, account, token, None)
        target = IPv4Address(lease.network.spec.host)
        controller, path = lease.attach(policy, nets, (('udp', target, 45678),), mark=45678)
        dns = JournalDNS.start(journal, lease, DNSSeed(None, ()), service_view='chain-applications')
        dns.start_transports()
        dns.start_activation()
        view = ChainDNS('workspace.test', IPv4Address('198.51.100.4'),
                        (('peer.workspace.test', IPv4Address('192.0.2.9')),))
        forwarder = JournalForwarder.start(journal, dns, view)
        forwarder.publish(path)
        controller.renew(path)
        before = journal.snapshot()
        for options in ({'host_bus': True}, {'chain_forwarder': forwarder}):
            try:
                JournalSession.prepare(journal, dns, **options)
            except JournalRetained:
                require(journal.snapshot() == before, 'Partial login altered the journal')
            else:
                raise RuntimeError('Incomplete application preparation was accepted')
        child = JournalSession.prepare(journal, dns, host_bus=True, chain_forwarder=forwarder)
        child.host_bus.verify()
        subprocess.run(['systemctl', 'start', child.manager.name], check=True, timeout=30)
        child.manager.verify_policy(child.manager.info())
        query(child.host_bus.scope, dns.files.network, '192.0.2.9', user_unit=True)
        if channel is None:
            subprocess.run(['systemctl', 'stop', child.manager.name, 'user-runtime-dir@1003.service'],
                           check=True, timeout=30)
            child.close()
            require(lease.network.retired, 'Child shutdown did not revoke the gateway')
            forwarder.close()
            dns.close()
            lease.detach()
            lease.close()
            child.release_handles()
            require(not journal.snapshot()['profiles'], 'Normal child retirement retained the journal')
            print('PASS normal protected manager retirement', flush=True)
            return
        channel.sendall(token.encode('ascii'))
        signal.pause()


def check_prepared_crash(store, token):
    policy = Path('/run/systemd/system/user@1003.service.d/90-karyo-profile.conf')
    with RuntimeJournal() as journal:
        before = journal.snapshot()
        require(before['schema'] == 30 and {'outer_dns', 'inner_dns', 'activation_bus'} <= journal.record(token).keys(),
                'Missing protected session transport inventory')
        require(policy.is_file(), 'Missing protected session policy')
        registry = SessionRegistry(journal, store).restore()
        require(registry.deferred == {token} and not registry.profiles, 'Busy manager was adopted')
        require(before == journal.snapshot() and policy.is_file(), 'Busy manager lost its policy')
        name = 'karyo-' + token + '-apps'
        link = json.loads(subprocess.check_output(['ip', '-n', name, '-j', 'link', 'show', 'eth0']))[0]
        require('UP' not in link['flags'], 'Manager retained an application uplink after owner loss')
        # Only the disposable guest controls this isolated user manager.
        subprocess.run(['systemctl', 'stop', 'user@1003.service', 'user-runtime-dir@1003.service'],
                       check=True, timeout=30)
        registry.poll()
        require(not registry.deferred and not journal.snapshot()['profiles'], 'Stale child session')
        require(not policy.parent.exists(), 'Prepared user manager policy was retained')
        print('PASS owner loss quarantined the active manager and retired it after exit', flush=True)


def crash(store, policy, nets, owner=service_owner):
    # The fixture has no login or password database for the disposable user.
    accounts = SimpleNamespace(by_uid=LocalAccounts().by_uid, expiry_day=lambda name: None,
                               password_hash=lambda name: 'test')
    sessions = SimpleNamespace(owners=lambda uid: ())
    if owner is prepared_child:
        prepared_child(store, None, accounts, sessions, policy, nets)
    parent, channel = socket.socketpair(type=socket.SOCK_SEQPACKET)
    pid = os.fork()
    if pid == 0:
        parent.close()
        try:
            owner(store, channel, accounts, sessions, policy, nets)
        except BaseException:
            traceback.print_exc()
        os._exit(1)
    channel.close()
    try:
        parent.settimeout(90)
        token = parent.recv(64).decode('ascii')
        require(len(token) == 32, 'No service owner receipt')
    finally:
        parent.close()
        os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
    require(os.waitstatus_to_exitcode(status) == -signal.SIGKILL, 'Owner was not killed')

    if owner is prepared_child:
        return check_prepared_crash(store, token)
    name = 'karyo-' + token + '-apps'
    with RuntimeJournal() as journal:
        before = journal.snapshot()
        record = journal.record(token)
        units = [record['dns']['bus'], record['dns']['resolver'], record['host_bus']['unit'],
                 record['chain_dns']['unit'], record['activation_bus']['unit']]
        units.extend(record[key][name] for key in ('outer_dns', 'inner_dns') for name in ('bus', 'resolver'))
        require(before['schema'] == 30, 'Missing service recovery schema')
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
        print('PASS both transport resolvers and buses survived quarantine and retired', flush=True)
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
    with store.locked():
        from karyo_profiles.model import DesktopSettings
        store.save_settings(LocalAccounts().by_uid(1003).name, DesktopSettings(vpn='chain', vpn_chain=policy))
    crash(store, policy, nets)
    crash(store, policy, nets, prepared_child)
    with store.locked():
        neighbor.verify()
        neighbor.close()
    require(not list(Path('/run/netns').iterdir()), 'Leftover workspace networks')
    print('PASS all owned services stopped and neighbor preserved', flush=True)


if __name__ == '__main__':
    main()
