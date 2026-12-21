# SPDX-License-Identifier: GPL-3.0-or-later
"""Atomic nft batches for dedicated VPN gateway namespaces.

Use one table at each hop. The inner gateway receives applications.
The outer gateway receives the inner service's carrier traffic. Never install this table on the host or in a
shared application namespace: its forwarding default is deliberately drop.

The owner installs once before bringing up the application link. Keep the
table for the namespace lifetime. A path change rotates the name of the
empty permit set in one transaction so a delayed renewal cannot reopen it.
"""
from dataclasses import dataclass, replace
from ipaddress import IPv4Address

from .vpn_chain import OuterState, PathGeneration, Transport


TABLE = 'inet karyo_chain'
# A crashed controller must not leave a permanent authorization. This deadline
# is a backstop, not the group restriction: that binding must hold for every packet.
LEASE_SECONDS = 3


def _index(value):
    if type(value) is not int or not 1 < value < 2**31:
        raise ValueError('Expected a non-loopback kernel link index')
    return value


@dataclass(frozen=True)
class _ForwardGate:
    path: PathGeneration
    app_index: int
    source: IPv4Address

    def __post_init__(self):
        if not isinstance(self.path, PathGeneration):
            raise ValueError('Missing VPN path generation')
        _index(self.app_index)
        if (type(self.source) is not IPv4Address or self.source.is_unspecified
                or self.source.is_loopback or self.source.is_multicast or self.source.is_reserved):
            raise ValueError('Invalid application link address')

    @property
    def permit(self):
        return 'permit_' + self.path.generation

    def _rules(self):
        # Both directions consult the live set even for established traffic.
        # IPv6 stays closed until a protected dual-stack path is supported.
        return (
            f'create set {TABLE} {self.permit} {{ type iface_index; flags timeout; '
            f'timeout {LEASE_SECONDS}s; }}\n'
            f'add rule {TABLE} transit meta iif {self.app_index} meta oif @{self.permit} '
            f'ip saddr {self.source} meta l4proto {{ tcp, udp }} accept\n'
            f'add rule {TABLE} transit meta iif @{self.permit} meta oif {self.app_index} '
            f'ip daddr {self.source} ct state {{ established, related }} accept\n'
            f'add rule {TABLE} transit drop\n'
            f'add rule {TABLE} translate meta iif {self.app_index} meta oif @{self.permit} '
            f'ip saddr {self.source} masquerade\n'
        )

    def install(self):
        # Block access to services listening on the router as well. A client
        # must not reach a local proxy to use the daemon's recovery transport.
        return (
            f'create table {TABLE}\n'
            f'create chain {TABLE} input {{ type filter hook input priority -10; policy accept; }}\n'
            f'add rule {TABLE} input meta iif {self.app_index} drop\n'
            f'create chain {TABLE} forward {{ type filter hook forward priority -10; policy drop; }}\n'
            f'create chain {TABLE} transit\n'
            f'add rule {TABLE} forward jump transit\n'
            # A routing daemon can prepend established-flow accepts to base
            # forward chains. Check the same live set again before source NAT,
            # including replies after reverse NAT. Leave local carrier output alone.
            f'create chain {TABLE} boundary {{ type filter hook postrouting priority -101; policy accept; }}\n'
            f'add rule {TABLE} boundary meta iif {self.app_index} jump transit\n'
            f'add rule {TABLE} boundary meta oif {self.app_index} jump transit\n'
            f'add rule {TABLE} boundary ip saddr {self.source} jump transit\n'
            f'create chain {TABLE} translate {{ type nat hook postrouting priority srcnat; policy accept; }}\n'
            + self._rules()
        ).encode('ascii')

    def replace_path(self, new_path):
        new = replace(self, path=new_path)
        if self.permit == new.permit:
            raise ValueError('A path transition requires a new generation')
        # Referencing the old unique set also guards against an obsolete
        # transition racing a newer one. A failed batch has no partial effect.
        return (
            f'flush chain {TABLE} transit\n'
            f'flush chain {TABLE} translate\n'
            f'delete set {TABLE} {self.permit}\n'
            + new._rules()
        ).encode('ascii')

    def close(self):
        return f'flush set {TABLE} {self.permit}\n'.encode('ascii')

    def _grant(self, index):
        if type(index) is not int or not 1 < index < 2**31 or index == self.app_index:
            return self.close()
        return self.close() + (
            f'add element {TABLE} {self.permit} {{ {index} }}\n'
        ).encode('ascii')


class TransitGate(_ForwardGate):
    """From the application namespace to the exclusive inner tunnel."""

    def update(self, state, binding):
        if not self.path.permits_internet(state, binding):
            return self.close()
        return self._grant(binding.tunnel_index)


@dataclass(frozen=True)
class CarrierGate(_ForwardGate):
    """From the service link to the outer tunnel in its own namespace."""

    physical_index: int

    def __post_init__(self):
        super().__post_init__()
        if _index(self.physical_index) == self.app_index:
            raise ValueError('Carrier and physical links coincide')

    def update(self, state, path, tunnel_index):
        if (state not in (OuterState.ATTACHED, OuterState.UP) or path != self.path
                or self.path.transport is not Transport.THROUGH_OUTER
                or tunnel_index == self.physical_index):
            return self.close()
        return self._grant(tunnel_index)
