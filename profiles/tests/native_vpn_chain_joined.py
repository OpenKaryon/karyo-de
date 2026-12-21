# SPDX-License-Identifier: GPL-3.0-or-later
"""Two nested kernel tunnels in a disposable, diskless QA guest.

The fixture supplies exit group evidence. Real packet routing, peer endpoints,
source translation and delivery are observed independently of that evidence.
"""
from contextlib import contextmanager, closing
from dataclasses import replace
import errno
from ipaddress import IPv4Address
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
from karyo_profiles.vpn_chain_kernel import NetworkPin, kernel_controller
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


def topology():
    for name in NAMES:
        run('ip', 'netns', 'add', name)
        run('ip', '-n', name, 'link', 'set', 'lo', 'up')
        if name in ('observer', 'outer', 'service', 'first', 'exit'):
            with namespace(name):
                Path('/proc/sys/net/ipv4/ip_forward').write_text('1')
    run('ip', '-n', 'observer', 'addr', 'add', TARGET + '/32', 'dev', 'lo')
    for number, name in enumerate(('outer', 'first', 'service', 'exit', 'neighbor'), 1):
        link('observer', name, f'10.10.{number}')
        route(name, 'default', f'10.10.{number}.1')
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


def controller(stack, service, carrier, recovery):
    return kernel_controller(service, carrier, recovery,
                             applications=capture(stack, 'apps'), inner=capture(stack, 'service'),
                             outer=capture(stack, 'outer'))


def check_replacement():
    from contextlib import ExitStack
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
        topology()
        exercise()
    finally:
        for name in reversed(NAMES):
            if (Path('/run/netns') / name).exists():
                run('ip', 'netns', 'del', name)
        check(not run('ip', 'netns', 'list'), 'Guest cleanup failed')


if __name__ == '__main__':
    main()
