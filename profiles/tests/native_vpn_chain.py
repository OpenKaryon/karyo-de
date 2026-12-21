# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the actual Linux transit filter with two endpoint VRFs.

Run only in a fresh, disconnected disposable container. The three veth
pairs stand for application, tunnel and fallback links. No VPN daemon or
peer identity is simulated by the kernel: the test supplies owner evidence.
"""
from dataclasses import replace
from ipaddress import IPv4Address
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.vpn_chain import ChainPolicy, ExitBinding, OuterState, PathGeneration, Transport
from karyo_profiles.vpn_chain_guard import CarrierGate, LEASE_SECONDS, TransitGate


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def nft(data, reject=False):
    result = subprocess.run(['nft', '-f', '-'], input=data, capture_output=True, timeout=5)
    if reject:
        check(result.returncode != 0, 'An obsolete or duplicate operation was accepted')
    elif result.returncode:
        raise RuntimeError(result.stderr.decode())


def ip(*args):
    subprocess.run(['ip', *args], check=True, timeout=5)


def topology():
    check(Path('/.dockerenv').exists() and os.environ.get('KARYO_TEST_NETWORK') == 'disposable'
          and socket.if_nameindex() == [(1, 'lo')] and os.geteuid() == 0,
          'Use only an empty disposable container with its own network')
    check(Path('/proc/sys/net/ipv4/conf/all/accept_local').read_text().strip() == '1'
          and Path('/proc/sys/net/ipv4/ip_forward').read_text().strip() == '1',
          'VRF loopback fixture needs container-local forwarding and accept_local')
    for name, table in [('apps', '115'), ('remote', '116')]:
        ip('link', 'add', name, 'type', 'vrf', 'table', table)
        ip('link', 'set', name, 'up')
    for name, vrf, subnet in [('app', 'apps', '192.0.2'), ('tunnel', 'remote', '198.51.100'),
                              ('wan', 'remote', '203.0.113')]:
        end = name + 'p'
        ip('link', 'add', name, 'type', 'veth', 'peer', 'name', end)
        ip('link', 'set', end, 'master', vrf)
        for link, host in [(name, '1'), (end, '2')]:
            ip('address', 'add', subnet + '.' + host + '/24', 'dev', link)
            ip('link', 'set', link, 'up')
        for link, other, host in [(name, end, '2'), (end, name, '1')]:
            mac = Path('/sys/class/net', other, 'address').read_text().strip()
            ip('neigh', 'replace', subnet + '.' + host, 'lladdr', mac, 'nud', 'permanent', 'dev', link)
    ip('route', 'add', 'table', '115', 'default', 'via', '192.0.2.1', 'dev', 'appp')
    for link, zone, host in [('app', 1, 1), ('appp', 1, 2), ('tunnel', 2, 1), ('tunnelp', 2, 2)]:
        ip('-6', 'addr', 'add', f'2001:db8:{zone}::{host}/64', 'dev', link, 'nodad')
        other = link + 'p' if host == 1 else link[:-1]
        mac = Path('/sys/class/net', other, 'address').read_text().strip()
        ip('-6', 'neigh', 'replace', f'2001:db8:{zone}::{3-host}', 'lladdr', mac, 'nud', 'permanent', 'dev', link)
    ip('-6', 'route', 'add', 'table', '115', 'default', 'via', '2001:db8:1::1', 'dev', 'appp')
    ip('-6', 'route', 'add', 'table', '116', '2001:db8:1::/64', 'via', '2001:db8:2::1', 'dev', 'tunnelp')
    # Give the endpoint VRFs precedence over local delivery on the router.
    ip('rule', 'add', 'priority', '1100', 'lookup', 'local')
    ip('rule', 'del', 'priority', '0', 'lookup', 'local')
    ip('route', 'add', 'table', '116', '192.0.2.0/24', 'via', '198.51.100.1', 'dev', 'tunnelp')
    # Separate conntrack on the transit hop from the two endpoint VRFs.
    nft(b"""create table inet qa_fixture {
 chain zones { type filter hook prerouting priority raw; policy accept;
 iifname { "app", "tunnel", "wan" } ct zone set 23
 }
}
""")


def sock(vrf, addr, kind=socket.SOCK_DGRAM):
    s = socket.socket(socket.AF_INET6 if ':' in addr else socket.AF_INET, kind)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, vrf.encode())
    s.bind((addr, 0))
    s.settimeout(.45)
    return s


def blocked(receiver):
    try:
        data = receiver.recv(2048)
    except TimeoutError:
        return
    raise RuntimeError('Unexpected delivery on a closed path: ' + repr(data))


def datagram(sender, target, source=None):
    data = os.urandom(64)
    sender.sendto(data, target.getsockname())
    if source is None:
        blocked(target)
        return
    payload, peer = target.recvfrom(1024)
    check(payload == data and peer[0] == source, 'Wrong nonce or egress source')
    target.sendto(payload, peer)
    check(sender.recv(1024) == data, 'Return path failed')


def receive(stream, expected):
    value = stream.recv(len(expected), socket.MSG_WAITALL)
    check(value == expected, 'TCP data mismatch')


def carrier_test(path, transit, tunnel, source, target, direct):
    wan_index = socket.if_nametoindex('wan')
    gate = CarrierGate(path, transit.app_index, transit.source, wan_index)
    with sock('apps', source) as a, sock('remote', target) as b, sock('remote', direct) as wan:
        datagram(a, b, source)
        datagram(a, wan, source)
        nft(gate.install())
        datagram(a, b)
        datagram(a, wan)
        with sock('apps', source) as client:
            grant = gate.update(OuterState.UP, path, tunnel)
            nft(grant)
            datagram(client, b, '198.51.100.1')
            datagram(client, wan)
            nft(gate.update(OuterState.UP, path, wan_index))
            datagram(client, wan)
            datagram(client, b)
            nft(grant)
            datagram(client, b, '198.51.100.1')
            nft(gate.update(OuterState.LOST, path, tunnel))
            datagram(client, b)
            fallback = PathGeneration(replace(path.policy, outer_loss='direct-inner-only'),
                                      Transport.DIRECT_INNER_ONLY, 'b' * 32)
            nft(gate.replace_path(fallback))
            nft(grant, reject=True)
            nft(replace(gate, path=fallback).update(OuterState.LOST, fallback, wan_index))
            datagram(client, wan)
            datagram(client, b)
    print('PASS carrier forwarding, SNAT, loss and physical isolation')


def main():
    topology()
    policy = ChainPolicy('org.example.Carrier', 'org.example.Inner', 'qa-exit')
    path = PathGeneration(policy, Transport.THROUGH_OUTER, 'a' * 32)
    source, target, direct = '192.0.2.2', '198.51.100.2', '203.0.113.2'
    gate = TransitGate(path, socket.if_nametoindex('app'), IPv4Address(source))
    tunnel = socket.if_nametoindex('tunnel')
    if sys.argv[1:] == ['--carrier']:
        return carrier_test(path, gate, tunnel, source, target, direct)
    check(len(sys.argv) == 1, 'Unexpected test arguments')
    proof = ExitBinding(path, 'qa-exit', 'qa-member-a', exclusive=True, private_dns=True,
                        ipv4_protected=True, ipv6_protected=True, tunnel_index=tunnel)
    grant = gate.update(OuterState.UP, proof)
    with (sock('apps', source) as a, sock('remote', target) as b, sock('remote', direct) as wan,
          sock('apps', '2001:db8:1::2') as a6, sock('remote', '2001:db8:2::2') as b6,
          socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as gateway):
        gateway.bind(('192.0.2.1', 0))
        gateway.settimeout(.45)
        a.sendto(b'gateway', gateway.getsockname())
        check(gateway.recv(1024) == b'gateway', 'Gateway positive control failed')
        # Positive controls before installing the table. Both paths are real.
        datagram(a6, b6, '2001:db8:1::2')
        datagram(a, wan, source)
        datagram(a, b, source)
        nft(gate.install())
        nft(gate.install(), reject=True)
        datagram(a, b)
        datagram(a, wan)
        nft(grant)
        a.sendto(b'gateway', gateway.getsockname())
        blocked(gateway)
        datagram(a6, b6)
        with sock('apps', source) as client:
            datagram(client, b, '198.51.100.1')
            datagram(client, wan)
            ip('route', 'add', target + '/32', 'via', '203.0.113.2', 'dev', 'wan')
            datagram(client, b)
            ip('route', 'del', target + '/32', 'via', '203.0.113.2', 'dev', 'wan')
            datagram(client, b, '198.51.100.1')
            nft(gate.update(OuterState.LOST, proof))
            datagram(client, b)
            alternate = replace(proof, peer='qa-member-b')
            nft(gate.update(OuterState.UP, alternate))
            datagram(client, b, '198.51.100.1')
            nft(gate.update(OuterState.UP, replace(alternate, exit_group='different')))
            datagram(client, b)
            nft(grant)
            with sock('apps', source, socket.SOCK_STREAM) as tcp, sock('remote', target, socket.SOCK_STREAM) as server:
                server.listen(1)
                tcp.connect(server.getsockname())
                accepted, peer = server.accept()
                with accepted:
                    accepted.settimeout(.45)
                    check(peer[0] == '198.51.100.1', 'Unexpected TCP source')
                    data = os.urandom(64)
                    tcp.sendall(data)
                    receive(accepted, data)
                    nft(gate.close())
                    tcp.sendall(data)
                    accepted.sendall(data)
                    blocked(accepted)
                    blocked(tcp)
            nft(grant)
            fallback = replace(path, policy=replace(policy, outer_loss='direct-inner-only'),
                               transport=Transport.DIRECT_INNER_ONLY, generation='b' * 32)
            rotate = gate.replace_path(fallback)
            nft(rotate)
            nft(grant, reject=True)
            datagram(client, b)
            next_gate = replace(gate, path=fallback)
            next_grant = next_gate.update(OuterState.LOST, replace(proof, path=fallback))
            nft(next_grant)
            nft(rotate, reject=True)
            datagram(client, b, '198.51.100.1')
            datagram(client, wan)
            nft(next_grant)
            time.sleep(LEASE_SECONDS + .25)
            datagram(client, b)
            nft(next_grant)
            datagram(client, b, '198.51.100.1')
            nft(next_gate.close())
            datagram(client, b)
    print('PASS kernel forwarding, NAT, reroute, TCP revocation, stale generation and expiry')


if __name__ == '__main__':
    main()
