# SPDX-License-Identifier: GPL-3.0-or-later
"""Restrict local carrier recovery in a dedicated outer namespace."""
from dataclasses import dataclass
from ipaddress import IPv4Address

from .vpn_chain import OuterState
from .vpn_chain_guard import LEASE_SECONDS, TABLE, _index


def _address(value):
    if (type(value) is not IPv4Address or value.is_unspecified or value.is_loopback
            or value.is_multicast or value.is_link_local or value.is_reserved or value.packed[0] == 0):
        raise ValueError('Invalid recovery address')


def validate_transport(source, endpoints, uid, mark):
    _address(source)
    if (uid is None) == (mark is None):
        raise ValueError('Select exactly one transport identity')
    if uid is not None and (type(uid) is not int or not 1 <= uid < 65534):
        raise ValueError('Invalid transport UID')
    if mark is not None and (type(mark) is not int or not 1 <= mark < 2**32):
        raise ValueError('Invalid kernel transport mark')
    validate_endpoints(source, endpoints)


def validate_endpoints(source, endpoints):
    if type(endpoints) is not tuple or not 1 <= len(endpoints) <= 128:
        raise ValueError('Missing or excessive recovery destinations')
    for endpoint in endpoints:
        if type(endpoint) is not tuple or len(endpoint) != 3:
            raise ValueError('Invalid recovery destination')
        proto, addr, port = endpoint
        _address(addr)
        if (type(proto) is not str or proto not in ('tcp', 'udp') or addr == source
                or type(port) is not int or not 1 <= port <= 65535):
            raise ValueError('Invalid recovery destination')
    if len(set(endpoints)) != len(endpoints):
        raise ValueError('Duplicate recovery destination')


@dataclass(frozen=True)
class RecoveryGate:
    """Fixed per-lifetime transport destinations supplied by the owner.

    Only the captured carrier runs in this network. Match user sockets by
    their UID or an owner-configured kernel tunnel by its nonzero mark.
    A mark or UID is not an authorization to enter the namespace.
    """

    physical_index: int
    source: IPv4Address
    endpoints: tuple
    uid: int | None = None
    mark: int | None = None

    def __post_init__(self):
        _index(self.physical_index)
        validate_transport(self.source, self.endpoints, self.uid, self.mark)

    def install(self):
        identity = f'meta skuid {self.uid}' if self.uid is not None else f'meta mark {self.mark}'
        match = (f'meta oif {self.physical_index} ip saddr {self.source} '
                 'meta l4proto { tcp, udp } meta l4proto . ip daddr . th dport @recovery')
        return (
            f'create set {TABLE} recovery {{ type inet_proto . ipv4_addr . inet_service; '
            f'flags timeout; timeout {LEASE_SECONDS}s; }}\n'
            f'add rule {TABLE} input meta iif {self.physical_index} ip daddr {self.source} '
            f'ct state established meta l4proto {{ tcp, udp }} '
            f'meta l4proto . ip saddr . th sport @recovery accept\n'
            f'add rule {TABLE} input meta iif {self.physical_index} drop\n'
            f'create chain {TABLE} local_out {{ type filter hook output priority 100; policy drop; }}\n'
            f'add rule {TABLE} local_out meta oif 1 accept\n'
            f'add rule {TABLE} local_out {identity} {match} accept\n'
            f'create chain {TABLE} final_out {{ type filter hook postrouting priority 110; policy accept; }}\n'
            f'add rule {TABLE} final_out {match} accept\n'
            f'add rule {TABLE} final_out meta oif {self.physical_index} drop\n'
        ).encode('ascii')

    def close(self):
        return f'flush set {TABLE} recovery\n'.encode('ascii')

    def update(self, state):
        if state not in (OuterState.STARTING, OuterState.ATTACHED, OuterState.UP, OuterState.LOST):
            return self.close()
        values = ', '.join(f'{proto} . {addr} . {port}' for proto, addr, port in self.endpoints)
        return self.close() + f'add element {TABLE} recovery {{ {values} }}\n'.encode('ascii')
