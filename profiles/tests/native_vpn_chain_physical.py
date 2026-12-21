# SPDX-License-Identifier: GPL-3.0-or-later
"""Two emulated PCI adapters wired exclusively to one internal QEMU hub."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess

from karyo_profiles.underlay import discover_underlay
from native_vpn_chain_services import require


PEER = 'qa-observer'
TARGET = ('198.51.100.5', 45678)
SOURCE = '192.0.2.2'
GATEWAY = '192.0.2.1'
SYSCTL = Path('/proc/sys/net/ipv4/ip_forward')
_baseline = None


def run(*args):
    return subprocess.check_output(args, timeout=8)


def routes():
    return (run('ip', '-4', '-j', 'rule'), run('ip', '-4', '-j', 'route', 'show', 'table', 'main'),
            run('nft', '-j', 'list', 'tables'))


def setup():
    global _baseline
    boot = Path('/proc/cmdline').read_text().split()
    require('karyo_chain_test=disposable' in boot and 'karyo_test_hub=1' in boot
            and Path('/lab/native_vpn_chain_physical.py').samefile(__file__)
            and SYSCTL.read_text().strip() == '0', 'Expected a fresh isolated hub guest')
    for driver in ('virtio_pci', 'virtio_net'):
        run('modprobe', driver)
    adapters = [link for link in json.loads(run('ip', '-j', 'link')) if link['ifname'] != 'lo']
    require(len(adapters) == 2 and all('UP' not in row['flags'] for row in adapters)
            and not json.loads(run('ip', '-j', '-4', 'route')), 'Unexpected existing interfaces')
    by_mac = {link['address']: link['ifname'] for link in adapters}
    local, remote = (by_mac[f'52:54:00:41:52:0{i}'] for i in (1, 2))
    run('ip', 'netns', 'add', PEER)
    run('ip', 'link', 'set', remote, 'netns', PEER)
    run('ip', '-n', PEER, 'link', 'set', 'lo', 'up')
    run('ip', '-n', PEER, 'address', 'add', TARGET[0] + '/32', 'dev', 'lo')
    run('ip', '-n', PEER, 'address', 'add', GATEWAY + '/30', 'dev', remote)
    run('ip', '-n', PEER, 'link', 'set', remote, 'up')
    run('ip', 'address', 'add', SOURCE + '/30', 'dev', local)
    run('ip', 'link', 'set', local, 'up')
    run('ip', 'route', 'add', 'default', 'via', GATEWAY, 'dev', local)
    SYSCTL.write_text('1')
    _baseline = routes()
    print('PASS isolated adapter pair prepared', flush=True)


def selected():
    if _baseline is None:
        return None
    physical = discover_underlay()
    require(physical.gateway == GATEWAY and physical.address == SOURCE, 'Wrong physical interface')
    return physical


@contextmanager
def udp(name):
    with open('/proc/thread-self/ns/net', 'rb') as previous, open('/run/netns/' + name, 'rb') as current:
        os.setns(current.fileno(), os.CLONE_NEWNET)
        try:
            sock = socket.socket(type=socket.SOCK_DGRAM)
        finally:
            os.setns(previous.fileno(), os.CLONE_NEWNET)
    with sock:
        sock.settimeout(1)
        yield sock


def refused(sender, receiver):
    try:
        sender.sendto(secrets.token_bytes(32), TARGET)
    except PermissionError:
        pass
    try:
        receiver.recvfrom(1024)
    except TimeoutError:
        return
    raise AssertionError('Unexpected packet received on the simulated physical network')


def routed_probe(carrier, receiver):
    message = secrets.token_bytes(32)
    carrier.sendto(message, TARGET)
    data, peer = receiver.recvfrom(1024)
    require(data == message and peer[0] == SOURCE, 'Unexpected recovery source or payload')
    receiver.sendto(message, peer)
    require(carrier.recvfrom(1024) == (message, TARGET), 'No recovery response')


@contextmanager
def observe_route(alternate):
    script = f"""
table inet qa_path {{
    chain before {{
        type filter hook postrouting priority 105; policy accept;
        ip daddr {TARGET[0]} udp dport {TARGET[1]} rt ip nexthop {alternate} counter
    }}
    chain after {{
        type filter hook postrouting priority 115; policy accept;
        ip daddr {TARGET[0]} udp dport {TARGET[1]} rt ip nexthop {alternate} counter
    }}
}}
"""
    subprocess.run(['nft', '-f', '-'], input=script.encode('ascii'), check=True, timeout=5)
    try:
        yield
        rules = json.loads(run('nft', '-j', 'list', 'table', 'inet', 'qa_path'))['nftables']
        counts = {item['rule']['chain']: expr['counter']['packets']
                  for item in rules if 'rule' in item
                  for expr in item['rule']['expr'] if 'counter' in expr}
        require(counts == {'before': 1, 'after': 0}, f'Unexpected host path counters {counts}')
    finally:
        run('nft', 'delete', 'table', 'inet', 'qa_path')


def change_route(child, path, carrier, receiver):
    # The second next hop belongs to the very same receiver on the same
    # adapter. It would deliver the datagram unless the host guard stops it.
    physical = child.forwarding.gateway.physical
    owner = child.network.network.controller
    table = str(child.forwarding.gateway.table)
    alternate = '192.0.2.6'
    remote = next(link['ifname'] for link in json.loads(run('ip', '-n', PEER, '-j', 'link'))
                  if link['ifname'] != 'lo')
    run('ip', '-n', PEER, 'address', 'add', alternate + '/32', 'dev', remote)
    route = (TARGET[0] + '/32', 'via', alternate, 'dev', physical.interface, 'onlink', 'table', table)
    run('ip', 'route', 'add', *route)
    try:
        spec = child.network.network.spec
        decision, = json.loads(run('ip', '-j', 'route', 'get', TARGET[0], 'from',
                                   spec.guest, 'iif', spec.interface))
        require(decision.get('gateway') == alternate and decision.get('dev') == physical.interface,
                'The alternate host route was not selected')
        with observe_route(alternate):
            require(owner.renew(path), 'Expected a current recovery permit')
            refused(carrier, receiver)
    finally:
        run('ip', 'route', 'del', *route)
        run('ip', '-n', PEER, 'address', 'del', alternate + '/32', 'dev', remote)
    child.forwarding.verify()
    require(owner.renew(path), 'Lost the recovery path')
    routed_probe(carrier, receiver)
    print('PASS existing carrier socket could not follow a different next hop', flush=True)


def verify(child, path, plan):
    schema = 30 if plan.inner_digest is not None or plan.outer_digest is not None else 28
    if schema == 30:
        require(child.dns.activation is not None, 'Missing activation channel')
    if plan.inventory_digest is not None:
        schema = 32
        record = child.journal.record(child.token)
        require('host_bus' not in record and record['host_network_policy']['pending'] is None
                and child.host_bus is None, 'Missing the registered UID policy')
    require(child.journal.snapshot()['schema'] == schema, 'Transport services were not journaled')
    child.dns.verify_transports()
    for role in ('outer', 'inner'):
        target = child.dns.transports[role].files.network
        require(target.domain is child.network.network.domains[role], 'Wrong transport domain')
    print('PASS transport resolvers captured by the first desktop entry', flush=True)
    require(child.forwarding.gateway.physical == plan.physical, 'Missing captured host forwarding')
    uplink = child.network.network
    with udp(PEER) as receiver, udp(uplink.domains['outer'].name) as carrier, udp(
            uplink.domains['apps'].name) as application:
        receiver.bind(TARGET)
        if plan.mark is None:
            # The external test supplies a user-owned TCP client. Neither
            # this root socket nor the application can use the UDP target.
            from karyo_profiles.vpn_chain import Transport
            require(plan.transport_uid == plan.account.uid and path.transport is Transport.BLOCKED,
                    'Expected a user-owned recovery path')
            refused(carrier, receiver)
            refused(application, receiver)
            print('PASS unrelated datagrams blocked during user transport recovery', flush=True)
            return
        carrier.setsockopt(socket.SOL_SOCKET, socket.SO_MARK, plan.mark)
        refused(carrier, receiver)
        refused(application, receiver)
        uplink.controller.renew(path)
        routed_probe(carrier, receiver)
        refused(application, receiver)
        change_route(child, path, carrier, receiver)
    print('PASS closed startup and restricted recovery across isolated NICs', flush=True)


def cleanup():
    require(_baseline is not None and SYSCTL.read_text().strip() == '1' and routes() == _baseline,
            'Host routing, forwarding or firewall inventory changed')
    SYSCTL.write_text('0')
    run('ip', 'netns', 'delete', PEER)
    print('PASS original host routes and firewall inventory', flush=True)
