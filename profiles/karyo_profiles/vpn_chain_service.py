# SPDX-License-Identifier: GPL-3.0-or-later
"""Coordinate transport and application permits in the inner service netns.

The owner pins two numbered uplinks for the namespace lifetime. The carrier
uplink terminates behind a separate outer filter. The optional direct uplink
does not traverse the outer namespace. Applications have neither uplink.
"""
from dataclasses import dataclass, replace
from ipaddress import IPv4Address

from .vpn_chain import ExitBinding, OuterState, Transport
from .vpn_chain_guard import LEASE_SECONDS, TABLE, TransitGate, _index


@dataclass(frozen=True)
class Uplink:
    index: int
    address: IPv4Address

    def __post_init__(self):
        _index(self.index)
        if (type(self.address) is not IPv4Address or self.address.is_unspecified
                or self.address.is_loopback or self.address.is_multicast or self.address.is_reserved):
            raise ValueError('Invalid service link address')


@dataclass(frozen=True)
class ServiceGate:
    applications: TransitGate
    carrier: Uplink
    direct: Uplink | None = None

    def __post_init__(self):
        if not isinstance(self.applications, TransitGate) or not isinstance(self.carrier, Uplink):
            raise ValueError('Missing service links')
        if self.direct is not None and not isinstance(self.direct, Uplink):
            raise ValueError('Invalid direct link')
        indices = [self.applications.app_index, self.carrier.index]
        sources = [self.applications.source, self.carrier.address]
        if self.direct is not None:
            indices.append(self.direct.index)
            sources.append(self.direct.address)
        if len(set(indices)) != len(indices) or len(set(sources)) != len(sources):
            raise ValueError('Ambiguous service links')

    @property
    def permit(self):
        return 'transport_' + self.applications.path.generation

    def _output(self):
        # The daemon and kernel transport sockets use LOCAL_OUT. An old
        # socket with the previous source address must reconnect. Protect
        # the final egress as well, after any route or source rewrites.
        rules = (
            f'create set {TABLE} {self.permit} {{ type iface_index . ipv4_addr; '
            f'flags timeout; timeout {LEASE_SECONDS}s; }}\n'
            f'add rule {TABLE} output meta oif 1 accept\n'
            f'add rule {TABLE} output meta l4proto {{ tcp, udp }} '
            f'meta oif . ip saddr @{self.permit} accept\n'
        )
        for link in (self.carrier, self.direct):
            if link is not None:
                rules += (
                    f'add rule {TABLE} egress meta oif {link.index} '
                    f'meta l4proto {{ tcp, udp }} meta oif . ip saddr @{self.permit} accept\n'
                    f'add rule {TABLE} egress meta oif {link.index} drop\n'
                )
        return rules.encode('ascii')

    def install(self):
        return self.applications.install() + (
            f'create chain {TABLE} output {{ type filter hook output priority 100; policy drop; }}\n'
            f'create chain {TABLE} egress {{ type filter hook postrouting priority 110; policy accept; }}\n'
        ).encode('ascii') + self._output()

    def replace_path(self, new_path):
        new = replace(self, applications=replace(self.applications, path=new_path))
        batch = self.applications.replace_path(new_path) + (
            f'flush chain {TABLE} output\n'
            f'flush chain {TABLE} egress\n'
            f'delete set {TABLE} {self.permit}\n'
        ).encode('ascii') + new._output()
        return new, batch

    def close(self):
        return self.applications.close() + f'flush set {TABLE} {self.permit}\n'.encode('ascii')

    def transport(self, state: OuterState):
        """Refresh only the local daemon. Leave the forwarding set untouched."""
        closed = f'flush set {TABLE} {self.permit}\n'.encode('ascii')
        path = self.applications.path
        if path.policy.transport(state) is not path.transport or path.transport is Transport.BLOCKED:
            return closed
        link = self.carrier if path.transport is Transport.THROUGH_OUTER else self.direct
        if link is None:
            return closed
        return closed + (
            f'add element {TABLE} {self.permit} {{ {link.index} . {link.address} }}\n'
        ).encode('ascii')

    def forwarding(self, state: OuterState, binding: ExitBinding | None):
        """Refresh only the application set. Never rearm a transport link."""
        if self.applications.path.transport is Transport.DIRECT_INNER_ONLY and self.direct is None:
            return self.applications.close()
        if isinstance(binding, ExitBinding) and (
                binding.tunnel_index == self.carrier.index
                or self.direct is not None and binding.tunnel_index == self.direct.index):
            binding = None
        return self.applications.update(state, binding)

    def update(self, state: OuterState, binding: ExitBinding | None = None):
        """One transaction. Transport may bootstrap before an exit is ready."""
        return self.forwarding(state, binding) + self.transport(state)
