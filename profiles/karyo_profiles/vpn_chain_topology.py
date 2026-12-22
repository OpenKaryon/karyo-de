# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a closed gateway pair before bringing up any workspace interfaces.

The root supervisor owns four pinned networks throughout this call. Only
the upstream network may already have links. It supplies forwarding beyond
the pair and never contains application or VPN processes. On failure retain
the captures for teardown. Never retry by adopting partially created links.
"""
from dataclasses import dataclass
from ipaddress import IPv4Network
import json
import subprocess
from uuid import uuid4

from .networks import NetworkError
from .vpn_chain import ChainPolicy, PathGeneration, Transport
from .vpn_chain_guard import CarrierGate, TransitGate
from .vpn_chain_kernel import NetworkPin, kernel_controller
from .vpn_chain_recovery import RecoveryGate, validate_transport
from .vpn_chain_service import ServiceGate, Uplink


@dataclass(frozen=True)
class ChainSubnets:
    physical: IPv4Network
    carrier: IPv4Network
    applications: IPv4Network
    direct: IPv4Network | None = None

    def __post_init__(self):
        blocks = [self.physical, self.carrier, self.applications]
        if self.direct is not None:
            blocks.append(self.direct)
        for block in blocks:
            if (type(block) is not IPv4Network or block.prefixlen != 30 or not block.is_private
                    or block.is_link_local or block.is_loopback or block.is_reserved
                    or block.network_address.packed[0] == 0):
                raise ValueError('Expected private IPv4 point-to-point networks')
        if len(set(blocks)) != len(blocks):
            raise ValueError('Overlapping workspace gateway networks')


def _native(pin, *args, data=None, peer=None):
    with pin.checked() as current:
        fds = (current,) if peer is None else (current, peer)
        return subprocess.run(
            ['/usr/bin/nsenter', '--net=/proc/self/fd/' + str(current), '--', *args],
            pass_fds=fds, input=b'' if data is None else data,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C'}, cwd='/',
            timeout=3, check=True,
        ).stdout


def _ip(pin, *args, peer=None):
    return _native(pin, '/usr/sbin/ip', *args, peer=peer)


def _links(pin):
    rows = json.loads(_ip(pin, '-j', '-d', 'link', 'show'))
    indexed = {row['ifname']: row for row in rows}
    if len(indexed) != len(rows) or indexed['lo']['ifindex'] != 1:
        raise NetworkError('Ambiguous network link inventory')
    return indexed


@dataclass(frozen=True)
class _Pair:
    left: NetworkPin
    right: NetworkPin
    left_name: str
    right_name: str
    subnet: IPv4Network

    def create(self):
        with self.right.checked() as peer:
            _ip(self.left, 'link', 'add', 'name', self.left_name, 'type', 'veth',
                'peer', 'name', self.right_name, 'netns', '/proc/self/fd/' + str(peer), peer=peer)

    def verify_down(self, inventory):
        left = inventory[self.left][self.left_name]
        right = inventory[self.right][self.right_name]
        for local, remote in ((left, right), (right, left)):
            if (local['linkinfo']['info_kind'] != 'veth' or 'UP' in local['flags']
                    or 'master' in local or local['link_index'] != remote['ifindex']):
                raise NetworkError('Workspace link was enabled early or replaced')
        return left['ifindex'], right['ifindex']

    def enable(self):
        for pin, name, suffix in ((self.left, self.left_name, 1), (self.right, self.right_name, 2)):
            _ip(pin, 'address', 'add', str(self.subnet[suffix]) + '/30', 'dev', name)
            _ip(pin, 'link', 'set', 'dev', name, 'up')


@dataclass(frozen=True)
class ChainNetworks:
    upstream: NetworkPin
    outer: NetworkPin
    inner: NetworkPin
    applications: NetworkPin

    def __post_init__(self):
        pins = (self.upstream, self.outer, self.inner, self.applications)
        if any(type(p) is not NetworkPin for p in pins) or len({p.identity for p in pins}) != 4:
            raise ValueError('Expected four distinct captured networks')

    def _pairs(self, nets):
        pairs = [_Pair(self.upstream, self.outer, 'outer', 'eth0', nets.physical),
                 _Pair(self.outer, self.inner, 'service', 'outer', nets.carrier)]
        if nets.direct is not None:
            pairs.append(_Pair(self.upstream, self.inner, 'service', 'eth0', nets.direct))
        pairs.append(_Pair(self.inner, self.applications, 'apps', 'eth0', nets.applications))
        return pairs

    def _inventory(self):
        return {pin: _links(pin) for pin in (self.upstream, self.outer, self.inner, self.applications)}

    def start(self, policy, nets, endpoints, *, uid=None, mark=None, edits=None):
        """Install both empty gates. No route or recovery permission is renewed here."""
        if not isinstance(policy, ChainPolicy) or not isinstance(nets, ChainSubnets):
            raise ValueError('Missing workspace network policy')
        if policy.outer_loss == 'direct-inner-only' and nets.direct is None:
            raise ValueError('Missing direct service link')
        validate_transport(nets.physical[2], endpoints, uid, mark)
        pairs = self._pairs(nets)
        for _, address, _ in endpoints:
            if any(address in pair.subnet for pair in pairs):
                raise ValueError('Recovery endpoint overlaps a local link')
        before = self._inventory()
        local = (self.outer, self.inner, self.applications)
        if any(set(before[pin]) != {'lo'} for pin in local):
            raise NetworkError('Expected three fresh workspace networks')
        if {'outer', 'service'} & set(before[self.upstream]):
            raise NetworkError('Workspace upstream links already exist')
        for pin in local:
            _native(pin, '/usr/bin/tee', '/proc/sys/net/ipv6/conf/all/disable_ipv6',
                    '/proc/sys/net/ipv6/conf/default/disable_ipv6', data=b'1\n')
        # A closed gate also drops the final FIN from an exiting transport.
        # Bound retries on orphaned TCP sockets in the two disposable
        # service networks. Leave applications and the physical host alone.
        for pin in (self.outer, self.inner):
            _native(pin, '/usr/bin/tee', '/proc/sys/net/ipv4/tcp_orphan_retries', data=b'1\n')
        for pair in pairs:
            pair.create()
        inventory = self._inventory()
        indices = [pair.verify_down(inventory) for pair in pairs]

        path = PathGeneration(policy, Transport.BLOCKED, uuid4().hex)
        physical = indices[0][1]
        carrier = CarrierGate(path, indices[1][0], nets.carrier[2], physical)
        direct = Uplink(indices[2][1], nets.direct[2]) if nets.direct is not None else None
        service = ServiceGate(TransitGate(path, indices[-1][0], nets.applications[2]),
                              Uplink(indices[1][1], nets.carrier[2]), direct)
        recovery = RecoveryGate(physical, nets.physical[2], endpoints, uid=uid, mark=mark)
        owner = kernel_controller(service, carrier, recovery,
                                  applications=self.applications, inner=self.inner, outer=self.outer)
        owner.install(edits=edits)
        try:
            after = self._inventory()
            if (any(set(inventory[p]) != set(after[p]) for p in local)
                    or indices != [pair.verify_down(after) for pair in pairs]):
                raise NetworkError('Link changed during filter installation')
            for pin in local:
                _ip(pin, 'link', 'set', 'lo', 'up')
            for pin in (self.outer, self.inner):
                _native(pin, '/usr/bin/tee', '/proc/sys/net/ipv4/ip_forward', data=b'1\n')
            for pair in pairs:
                pair.enable()
            _ip(self.outer, 'route', 'add', 'default', 'via', str(nets.physical[1]), 'dev', 'eth0')
            _ip(self.applications, 'route', 'add', 'default', 'via', str(nets.applications[1]), 'dev', 'eth0')
        except BaseException:
            owner.retire()
            raise
        return owner, path

    def route(self, path, nets):
        """Call inside the owner's closed transition, before any permit is issued."""
        known = {('outer', str(nets.carrier[1]))}
        if nets.direct is not None:
            known.add(('eth0', str(nets.direct[1])))
        rows = json.loads(_ip(self.inner, '-j', 'route', 'show', 'table', 'main', 'default'))
        if len(rows) > 1:
            raise NetworkError('Ambiguous service default route')
        for row in rows:
            if ((row.get('dev'), row.get('gateway')) not in known
                    or row.get('protocol') != 'static' or row.get('metric') != 427):
                raise NetworkError('Unexpected service default route')
            _ip(self.inner, 'route', 'del', 'default', 'via', row['gateway'], 'dev', row['dev'],
                'proto', 'static', 'metric', '427')
        if path.transport is Transport.THROUGH_OUTER:
            gateway, link = nets.carrier[1], 'outer'
        elif path.transport is Transport.DIRECT_INNER_ONLY and nets.direct is not None:
            gateway, link = nets.direct[1], 'eth0'
        else:
            return
        _ip(self.inner, 'route', 'add', 'default', 'via', str(gateway), 'dev', link,
            'proto', 'static', 'metric', '427')
