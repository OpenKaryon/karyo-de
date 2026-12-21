# SPDX-License-Identifier: GPL-3.0-or-later
"""Two nested kernel tunnels in a disposable, diskless QA guest.

The fixture supplies exit group evidence. Real packet routing, peer endpoints,
source translation and delivery are observed independently of that evidence.
"""
from contextlib import contextmanager, closing, ExitStack
from dataclasses import replace
import errno
import json
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.vpn_chain import ChainPolicy, ExitBinding, OuterState, PathGeneration, Transport
from karyo_profiles.networks import NetworkError
from karyo_profiles.vpn_chain_kernel import NetworkPin
from karyo_profiles.vpn_chain_topology import ChainNetworks, ChainSubnets
from karyo_profiles.vpn_chain_guard import CarrierGate, TransitGate
from karyo_profiles.vpn_chain_service import ServiceGate, Uplink


NAMES = ('observer', 'outer', 'first', 'service', 'exit', 'apps', 'neighbor')
TARGET = '198.51.100.10'


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, data=None):
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, timeout=10, check=True).stdout


@contextmanager
def namespace(name):
    with open('/proc/thread-self/ns/net', 'rb') as previous, open('/run/netns/' + name, 'rb') as current:
        os.setns(current.fileno(), os.CLONE_NEWNET)
        try:
            yield
        finally:
            os.setns(previous.fileno(), os.CLONE_NEWNET)


def nft(ns, batch):
    with namespace(ns):
        run('nft', '-f', '-', data=batch)


def link(left, right, prefix):
    run('ip', 'link', 'add', right, 'netns', left, 'type', 'veth', 'peer', 'name', left, 'netns', right)
    for ns, dev, suffix in ((left, right, 1), (right, left, 2)):
        run('ip', '-n', ns, 'addr', 'add', f'{prefix}.{suffix}/24', 'dev', dev)
        run('ip', '-n', ns, 'link', 'set', dev, 'up')


def route(ns, dest, gateway):
    run('ip', '-n', ns, 'route', 'replace', dest, 'via', gateway)


def tunnel(client, server, endpoint, subnet):
    keys = {}
    for ns, suffix in ((client, 1), (server, 2)):
        with namespace(ns):
            run('ip', 'link', 'add', 'vpn', 'type', 'wireguard')
            run('ip', 'addr', 'add', f'{subnet}.{suffix}/24', 'dev', 'vpn')
            run('wg', 'set', 'vpn', 'listen-port', '49000', 'private-key', '/proc/self/fd/0', data=run('wg', 'genkey'))
            keys[ns] = run('wg', 'show', 'vpn', 'public-key').decode().strip()
            run('ip', 'link', 'set', 'vpn', 'mtu', '1320', 'up')
    with namespace(server):
        run('wg', 'set', 'vpn', 'peer', keys[client], 'allowed-ips', subnet + '.1/32')
        run('nft', '-f', '-', data=b"""table ip lab {
 chain translate { type nat hook postrouting priority srcnat; policy accept;
 iifname "vpn" oifname "observer" masquerade
 }
}
""")
    with namespace(client):
        run('wg', 'set', 'vpn', 'peer', keys[server], 'allowed-ips', '0.0.0.0/0',
            'endpoint', endpoint + ':49000')
        run('ip', 'route', 'replace', 'default', 'dev', 'vpn')


def topology(*, protected=False):
    for name in NAMES:
        run('ip', 'netns', 'add', name)
        if protected and name in ('outer', 'service', 'apps'):
            continue
        run('ip', '-n', name, 'link', 'set', 'lo', 'up')
        if name in ('observer', 'outer', 'service', 'first', 'exit'):
            with namespace(name):
                Path('/proc/sys/net/ipv4/ip_forward').write_text('1')
    run('ip', '-n', 'observer', 'addr', 'add', TARGET + '/32', 'dev', 'lo')
    for number, name in enumerate(('outer', 'first', 'service', 'exit', 'neighbor'), 1):
        if protected and name in ('outer', 'service'):
            continue
        link('observer', name, f'10.10.{number}')
        route(name, 'default', f'10.10.{number}.1')
    if protected:
        return
    link('outer', 'service', '10.11.1')
    link('service', 'apps', '10.11.2')
    route('apps', 'default', '10.11.2.1')
    route('outer', '10.10.2.2/32', '10.10.1.1')
    route('service', '10.10.4.2/32', '10.11.1.1')


def gates(path, *, install=True):
    index = socket.if_nametoindex
    with namespace('outer'):
        carrier = CarrierGate(path, index('service'), IPv4Address('10.11.1.2'), index('observer'))
        if install:
            run('nft', '-f', '-', data=carrier.install())
    with namespace('service'):
        apps = TransitGate(path, index('apps'), IPv4Address('10.11.2.2'))
        service = ServiceGate(apps, Uplink(index('outer'), IPv4Address('10.11.1.2')),
                              Uplink(index('observer'), IPv4Address('10.10.3.2')))
        if install:
            run('nft', '-f', '-', data=service.install())
    return carrier, service


def capture(stack, name):
    handle = stack.enter_context((Path('/run/netns') / name).open('rb'))
    info = os.fstat(handle.fileno())
    return NetworkPin(handle.fileno(), (info.st_dev, info.st_ino))


def protected_networks(stack, *, direct):
    roles = ChainNetworks(*(capture(stack, name) for name in ('observer', 'outer', 'service', 'apps')))
    nets = ChainSubnets(IPv4Network('10.10.1.0/30'), IPv4Network('10.11.1.0/30'),
                        IPv4Network('10.11.2.0/30'), IPv4Network('10.10.3.0/30') if direct else None)
    return roles, nets


def application_view(link, target, receiver):
    from types import SimpleNamespace
    from unittest.mock import patch
    from karyo_profiles.dns import DNSSeed, ResolverFiles, seed_private_dns
    from karyo_profiles.host_bus import HostBusScope, client_properties
    from karyo_profiles.services import ResolverServices
    from karyo_profiles.user_manager import UserManagerScope
    from karyo_profiles.vpn_chain_uplink import ApplicationNetwork

    network = ApplicationNetwork(link)
    network._empty()
    account = SimpleNamespace(uid=link.spec.uid, gid=link.spec.uid)
    accounts = SimpleNamespace(by_uid=lambda uid: account)
    seed = DNSSeed(None, ())
    for wrong in (link, network):
        try:
            ResolverFiles(wrong, seed, accounts)
        except NetworkError:
            pass
        else:
            raise RuntimeError('A gateway accepted the ordinary DNS projection')
    # The diskless guest has no service account or init system.
    with patch('karyo_profiles.dns.resolver_service_uid', return_value=990):
        files = ResolverFiles(network, seed, accounts, service_view='chain-applications')
    seed_private_dns(files)
    try:
        UserManagerScope(files)
    except NetworkError:
        pass
    else:
        raise RuntimeError('The unfiltered user manager was accepted')
    manager = UserManagerScope(files, host_bus=True)
    bus = HostBusScope(SimpleNamespace(files=files))
    services = ResolverServices(files)
    expected = 'NetworkNamespacePath=' + network.path
    for properties in (manager.contents.decode().splitlines(), client_properties(files),
                       bus.properties(), services.files.plan.resolver_properties()):
        check([v for v in properties if v.startswith('NetworkNamespacePath=')] == [expected],
              'Mismatched application projection')
    check(b':/run/dbus/system_bus_socket' in manager.contents, 'Unfiltered host bus')
    # Enter the exact path generated for systemd and drop both UID and GID.
    path = next(v.split('=', 1)[1] for v in manager.contents.decode().splitlines()
                if v.startswith('NetworkNamespacePath='))
    with namespace(Path(path).name):
        code = ('import os,socket,sys\n'
                'info=os.stat("/proc/self/ns/net")\n'
                'print(os.getuid(),info.st_dev,info.st_ino)\n'
                'with socket.socket(type=socket.SOCK_DGRAM) as sender:\n'
                '    try: sender.sendto(b"denied",(sys.argv[1],int(sys.argv[2])))\n'
                '    except PermissionError: pass\n')
        result = subprocess.run([sys.executable, '-B', '-c', code, target[0], str(target[1])],
                                user=account.uid, group=account.gid, extra_groups=(),
                                stdout=subprocess.PIPE, timeout=5, check=True)
    check(tuple(map(int, result.stdout.split())) == (account.uid, *link.roles.applications.identity),
          'The launch plan selected a different user or network')
    try:
        receiver.recvfrom(1024)
    except TimeoutError:
        pass
    else:
        raise RuntimeError('Application reached the physical recovery endpoint')
    print('PASS application UID, resolver and proxy projections agree, recovery unreachable', flush=True)
    return files


def profile_uplink():
    from karyo_profiles.networks import NetworkSpec, create_network
    from karyo_profiles.storage import ConfigStore
    from karyo_profiles.vpn_chain_uplink import ChainUplink

    def snapshot():
        return (run('ip', '-4', 'route', 'show', 'table', 'all'), run('ip', 'rule'),
                run('nft', 'list', 'ruleset'), Path('/proc/sys/net/ipv4/ip_forward').read_text(),
                sorted(socket.if_nameindex()))

    # Minimal diskless guests can use the equivalent BusyBox applet.
    sysctl = Path('/usr/sbin/sysctl')
    if not sysctl.exists():
        sysctl.symlink_to('/usr/bin/busybox')
    store = ConfigStore()
    original = snapshot()
    retries = Path('/proc/sys/net/ipv4/tcp_orphan_retries')
    initial = retries.read_text()
    with store.locked():
        neighbor = create_network(store, 1002)
        baseline = snapshot()
        link = ChainUplink(store, NetworkSpec(1003, uuid.uuid4().hex)).create()
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit', 'direct-inner-only')
        nets = ChainSubnets(*(IPv4Network(f'10.20.{n}.0/30') for n in range(1, 5)))
        with socket.socket(type=socket.SOCK_DGRAM) as receiver, socket.socket() as listener:
            listener.bind((link.spec.host, 0))
            listener.listen()
            listener.settimeout(3)
            receiver.settimeout(.35)
            receiver.bind((link.spec.host, 0))
            target = receiver.getsockname()
            endpoints = (('udp', IPv4Address(target[0]), target[1]),
                         ('tcp', IPv4Address(target[0]), listener.getsockname()[1]))
            owner, path = link.attach(policy, nets, endpoints, mark=45678)
            for role in ('inner', 'outer'):
                with namespace(link.domains[role].name):
                    check(retries.read_text().strip() == '1', 'Unbounded orphaned transport retries')
            for name in (link.name, neighbor.name, link.domains['apps'].name):
                with namespace(name):
                    check(retries.read_text() == initial, 'Non-transport TCP settings changed')
            check(retries.read_text() == initial, 'Host TCP settings changed')
            neighbor.verify()
            link.verify()
            with namespace(link.domains['outer'].name):
                with socket.socket(type=socket.SOCK_DGRAM) as sender:
                    sender.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 45678)
                    sender.settimeout(1)
                    try:
                        sender.sendto(b'closed', target)
                    except PermissionError:
                        pass
                    try:
                        receiver.recvfrom(1024)
                    except TimeoutError:
                        pass
                    else:
                        raise RuntimeError('Early recovery was forwarded')
            owner.renew(path)
            with namespace(link.domains['outer'].name), socket.socket(type=socket.SOCK_DGRAM) as sender:
                sender.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 45678)
                sender.settimeout(1)
                nonce = os.urandom(96)
                sender.sendto(nonce, target)
                packet, peer = receiver.recvfrom(1024)
                check(packet == nonce and peer[0] == link.spec.guest, 'Recovery used the wrong uplink')
                receiver.sendto(packet, peer)
                check(sender.recvfrom(1024) == (nonce, target), 'Recovery reply missing')
            print('PASS profile uplink admitted recovery only after renewal', flush=True)
            files = application_view(link, target, receiver)
            owner.renew(path)
            with namespace(link.domains['outer'].name):
                transport = socket.socket()
                transport.settimeout(3)
                transport.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, 45678)
                transport.connect(listener.getsockname())
            accepted, peer = listener.accept()
            check(peer[0] == link.spec.guest, 'TCP recovery used a different uplink')
            transport.sendall(nonce)
            accepted.settimeout(3)
            check(accepted.recv(len(nonce), socket.MSG_WAITALL) == nonce, 'Missing recovery payload')
            with namespace(link.domains['apps'].name):
                child = subprocess.Popen(['/usr/bin/sleep', '30'])
            try:
                try:
                    link.detach()
                except NetworkError:
                    check(link.retired and not link.uncertain and len(link.domains) == 3,
                          'Incomplete retention of busy networks')
                else:
                    raise RuntimeError('Busy workspace was discarded')
                check(child.poll() is None, 'Foreign consumer was terminated')
                files.network.verify()
                try:
                    files.network.check_admission()
                except NetworkError:
                    pass
                else:
                    raise RuntimeError('The retired workspace accepted new applications')
                link.verify()
                try:
                    owner.renew(path)
                except RuntimeError:
                    pass
                else:
                    raise RuntimeError('A busy but retired uplink was renewed')
                with namespace(link.domains['outer'].name), socket.socket(type=socket.SOCK_DGRAM) as retry:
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
                    raise RuntimeError('Retired workspace still reached the receiver')
            finally:
                child.terminate()
                child.wait(3)
                # The recovery filter is already closed. No FIN can reach
                # the receiver, even after the last socket owner exits.
                transport.close()
                accepted.close()
            link.detach()
            print('PASS closed TCP recovery socket released its gateway port', flush=True)
            link.detach()  # A repeated release must not touch the neighboring lease.
            link.close()
        neighbor.verify()
        check(snapshot() == baseline, 'Neighbor or host network state changed')
        neighbor.close()
    check(snapshot() == original and not run('ip', 'netns', 'list'), 'Profile network cleanup failed')
    print('PASS busy workspace retained, neighbor and host baselines restored', flush=True)


def interrupted_start():
    topology(protected=True)
    with ExitStack() as stack:
        roles, nets = protected_networks(stack, direct=True)
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit', 'direct-inner-only')
        nft('outer', b'create table inet karyo_chain\ncreate chain inet karyo_chain preexisting\n')
        with namespace('outer'):
            before = run('nft', 'list', 'ruleset')
        try:
            roles.start(policy, nets, (('udp', IPv4Address('10.10.2.2'), 49000),), mark=45678)
        except subprocess.CalledProcessError:
            pass
        else:
            raise RuntimeError('Second filter collision was ignored')
        with namespace('outer'):
            check(run('nft', 'list', 'ruleset') == before, 'Existing filter was changed')
        with namespace('service'):
            check(b'karyo_chain' in run('nft', 'list', 'tables'), 'First filter was never installed')
        for ns in ('outer', 'service', 'apps'):
            with namespace(ns):
                links = json.loads(run('ip', '-j', 'addr', 'show'))
                check(len(links) > 1 and all('UP' not in row['flags'] and not row['addr_info']
                                             for row in links if row['ifname'] != 'lo'),
                      'Link enabled before the second filter')
        probe('neighbor', '10.10.5.2')
        print('PASS interrupted startup kept all links down and foreign rules intact', flush=True)


def cold_start():
    topology(protected=True)
    with ExitStack() as stack:
        roles, nets = protected_networks(stack, direct=False)
        policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit')
        owner, path = roles.start(policy, nets, (('udp', IPv4Address('10.10.2.2'), 49000),), mark=45678)
        try:
            with namespace('service'):
                check(set(dict(socket.if_nameindex()).values()) == {'lo', 'apps', 'outer'},
                      'Strict service received a physical link')
                check(not run('ip', 'route', 'show', 'default'), 'Premature service route')
            with namespace('apps'):
                check(set(dict(socket.if_nameindex()).values()) == {'lo', 'eth0'}, 'Unexpected application link')
                check(not run('ip', '-6', 'addr', 'show'), 'Unexpected application IPv6')
            probe('apps', None)
            probe('neighbor', '10.10.5.2')
            print('PASS cold startup without a direct service link', flush=True)
        finally:
            owner.retire()


def check_replacement():
    name = 'replacement'
    run('ip', 'netns', 'add', name)
    try:
        with ExitStack() as stack:
            old = capture(stack, name)
            run('ip', 'netns', 'del', name)
            run('ip', 'netns', 'add', name)
            new = capture(stack, name)
            check(old.identity != new.identity, 'Expected a separate network')
            old._write(b'create table inet qa_original\n')
            with namespace(name):
                check(not run('nft', 'list', 'tables'), 'Transaction followed the new name')
            old._write(b'delete table inet qa_original\n')
            os.dup2(new.fd, old.fd, inheritable=False)
            try:
                old._write(b'create table inet qa_stale\n')
            except NetworkError:
                pass
            else:
                raise RuntimeError('Reused descriptor was accepted')
            with namespace(name):
                check(not run('nft', 'list', 'tables'), 'Replacement network was modified')
            print('PASS network name replacement and descriptor reuse', flush=True)
    finally:
        if (Path('/run/netns') / name).exists():
            run('ip', 'netns', 'del', name)


def endpoint(ns):
    with namespace(ns):
        return run('wg', 'show', 'vpn', 'endpoints').decode().split()[1].split(':')[0]


def dns_exchange():
    # A fresh query and its expected answer. No external resolver is involved.
    request = os.urandom(2)
    label = os.urandom(8).hex().encode('ascii')
    question = bytes([len(label)]) + label + b'\x04test\x00\x00\x01\x00\x01'
    query = request + struct.pack('!HHHHH', 0x0100, 1, 0, 0, 0) + question
    answer = request + struct.pack('!HHHHH', 0x8180, 1, 1, 0, 0) + question
    return query, answer + struct.pack('!HHHIH', 0xc00c, 1, 1, 0, 4) + socket.inet_aton(TARGET)


def probe(ns, expected, tcp=False, port=0):
    kind = socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM
    with namespace('observer'):
        receiver = socket.socket(type=kind)
    with closing(receiver), namespace(ns), socket.socket(type=kind) as sender:
        receiver.bind((TARGET, port))
        receiver.settimeout(2 if expected else .4)
        sender.settimeout(2 if expected else .4)
        data = os.urandom(96)
        expected_reply = data
        if port == 53:
            data, expected_reply = dns_exchange()
        if tcp:
            receiver.listen(1)
            try:
                sender.connect(receiver.getsockname())
            except TimeoutError:
                check(not expected, 'Missing TCP connection')
                return
            accepted, peer = receiver.accept()
            with accepted:
                accepted.settimeout(2)
                sender.sendall(data)
                packet = accepted.recv(len(data), socket.MSG_WAITALL)
                accepted.sendall(packet)
                reply = sender.recv(len(data), socket.MSG_WAITALL)
        else:
            sender.sendto(data, receiver.getsockname())
            try:
                packet, peer = receiver.recvfrom(1024)
            except TimeoutError:
                check(not expected, 'Missing UDP response')
                return
            receiver.sendto(expected_reply, peer)
            reply = sender.recv(1024)
        check(peer[0] == expected and packet == data and reply == expected_reply, 'Unexpected source or payload ' + peer[0])


def transport_probe(allowed):
    with namespace('observer'):
        observer = socket.socket(type=socket.SOCK_DGRAM)
    with closing(observer), namespace('service'), socket.socket(type=socket.SOCK_DGRAM) as client:
        observer.bind(('10.10.3.1', 0))
        observer.settimeout(.3)
        nonce = os.urandom(96)
        try:
            client.sendto(nonce, observer.getsockname())
        except OSError as error:
            if allowed or error.errno not in (errno.EPERM, errno.EACCES):
                raise
        try:
            data, peer = observer.recvfrom(1024)
        except TimeoutError:
            check(not allowed, 'Direct service transport unreachable')
            return
        check(allowed and data == nonce and peer[0] == '10.10.3.2', 'Unexpected direct transport')


def exercise():
    policy = ChainPolicy('org.example.Outer', 'org.example.Inner', 'qa-exit')
    path = PathGeneration(policy, Transport.THROUGH_OUTER, uuid.uuid4().hex)
    carrier, service = gates(path)
    probe('neighbor', '10.10.5.2')
    probe('apps', None)
    tunnel('outer', 'first', '10.10.2.2', '10.12.1')
    tunnel('service', 'exit', '10.10.4.2', '10.12.2')
    with namespace('outer'):
        tun = socket.if_nametoindex('vpn')
    with namespace('service'):
        inner = socket.if_nametoindex('vpn')
    proof = ExitBinding(path, 'qa-exit', 'qa-peer', exclusive=True, private_dns=True,
                        ipv4_protected=True, ipv6_protected=True, tunnel_index=inner)
    nft('outer', carrier.update(OuterState.UP, path, tun))
    nft('service', service.update(OuterState.UP, proof))
    probe('apps', '10.10.4.2')
    probe('apps', '10.10.4.2', tcp=True)
    probe('apps', '10.10.4.2', port=53)
    check(endpoint('exit') == '10.10.2.2', 'The inner transport skipped the carrier')
    check(endpoint('first') == '10.10.1.2', 'The outer transport used the wrong uplink')
    print('PASS nested UDP and TCP, application source and transport endpoints', flush=True)
    # Model a routing daemon that accepts traffic ahead of the owner's jump.
    nft('service', b'insert rule inet karyo_chain forward meta oifname "vpn" accept comment "qa-owned"\n')
    nft('service', service.applications.close())
    probe('apps', None)
    probe('apps', None, tcp=True)
    nft('service', service.update(OuterState.UP, proof))
    probe('apps', '10.10.4.2')
    print('PASS independent gate after an early forwarding verdict', flush=True)
    route('outer', '10.10.4.2/32', '10.10.1.1')
    probe('apps', None)
    nft('service', service.update(OuterState.LOST, proof))
    nft('outer', carrier.close())
    route('service', '10.10.4.2/32', '10.10.3.1')
    transport_probe(False)
    probe('apps', None, port=53)
    check(endpoint('exit') == '10.10.2.2', 'Strict mode leaked the transport source')
    probe('neighbor', '10.10.5.2')
    print('PASS strict loss, service isolation and neighbor', flush=True)
    fallback = PathGeneration(replace(policy, outer_loss='direct-inner-only'),
                              Transport.DIRECT_INNER_ONLY, uuid.uuid4().hex)
    service, batch = service.replace_path(fallback)
    nft('service', batch)
    nft('outer', carrier.replace_path(fallback))
    carrier = replace(carrier, path=fallback)
    with namespace('service'):
        check(b'qa-owned' in run('nft', 'list', 'chain', 'inet', 'karyo_chain', 'forward'),
              'Transport change erased another service rule')
    route('service', '10.10.4.2/32', '10.10.3.1')
    nft('service', service.update(OuterState.LOST))
    transport_probe(True)
    probe('apps', None)
    nft('service', service.update(OuterState.LOST, replace(proof, path=fallback)))
    probe('apps', '10.10.4.2', port=53)
    check(endpoint('exit') == '10.10.3.2', 'Inner service did not reconnect directly')
    probe('apps', '10.10.4.2', tcp=True)
    route('service', TARGET + '/32', '10.10.3.1')
    probe('apps', None)
    probe('neighbor', '10.10.5.2')
    print('PASS direct service recovery, DNS and blocked application reroute', flush=True)
    nft('service', service.close())
    run('ip', '-n', 'service', 'route', 'del', TARGET + '/32')
    run('ip', '-n', 'outer', 'route', 'del', '10.10.4.2/32')
    route('service', '10.10.4.2/32', '10.11.1.1')
    restored = replace(path, generation=uuid.uuid4().hex)
    service, batch = service.replace_path(restored)
    nft('service', batch)
    nft('outer', carrier.replace_path(restored))
    carrier = replace(carrier, path=restored)
    nft('outer', carrier.update(OuterState.UP, restored, tun))
    nft('service', service.update(OuterState.UP, replace(proof, path=restored)))
    probe('apps', '10.10.4.2')
    check(endpoint('exit') == '10.10.2.2', 'Failed to restore carrier')
    transport_probe(False)
    run('ip', '-n', 'service', 'link', 'del', 'vpn')
    route('service', 'default', '10.10.3.1')
    probe('apps', None)
    probe('neighbor', '10.10.5.2')
    print('PASS return to carrier and inner interface loss', flush=True)


def main():
    check('karyo_chain_test=disposable' in Path('/proc/cmdline').read_text().split()
          and os.geteuid() == 0 and socket.if_nameindex() == [(1, 'lo')]
          and not run('ip', 'netns', 'list'), 'Only use a fresh, isolated QA guest')
    try:
        check_replacement()
        profile_uplink()
        import native_vpn_chain_recovery
        native_vpn_chain_recovery.exercise(sys.modules[__name__])
        for scenario in (interrupted_start, cold_start):
            scenario()
            for name in reversed(NAMES):
                run('ip', 'netns', 'del', name)
        topology()
        exercise()
    finally:
        for name in reversed(NAMES):
            if (Path('/run/netns') / name).exists():
                run('ip', 'netns', 'del', name)
        check(not run('ip', 'netns', 'list'), 'Guest cleanup failed')


if __name__ == '__main__':
    main()
