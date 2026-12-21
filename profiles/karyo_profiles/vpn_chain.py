# SPDX-License-Identifier: GPL-3.0-or-later
"""Decide the transport and application gates for one protected workspace.

This pure policy never changes a route. The network owner must close the
application gate before every path change, apply the transport decision and
obtain a fresh observation in the resulting generation. An observation
describes a kernel-enforced binding, not a status string from the client.
"""
from dataclasses import dataclass
from enum import Enum
import re

from .service_declaration import identifier


class OuterState(Enum):
    STARTING = 'starting'
    ATTACHED = 'attached'
    UP = 'up'
    LOST = 'lost'
    STOPPED = 'stopped'


class Transport(Enum):
    BLOCKED = 'blocked'
    THROUGH_OUTER = 'through-outer'
    DIRECT_INNER_ONLY = 'direct-inner-only'


@dataclass(frozen=True)
class ChainPolicy:
    outer: str
    inner: str
    exit_group: str
    outer_loss: str = 'block'

    def __post_init__(self):
        if identifier(self.outer) == identifier(self.inner):
            raise ValueError('A VPN chain requires two different declarations')
        # Opaque stable routing group ID. Never match a display label.
        if not isinstance(self.exit_group, str) or not re.fullmatch(
                r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', self.exit_group):
            raise ValueError('Invalid exit group ID')
        if self.outer_loss not in ('block', 'direct-inner-only'):
            raise ValueError('Unknown outer VPN loss policy')

    @classmethod
    def parse(cls, value):
        required = {'outer', 'inner', 'exit_group'}
        if not isinstance(value, dict) or not required <= value.keys() <= required | {'outer_loss'}:
            raise ValueError('Expected one outer worker, one inner service and one exit group')
        return cls(**value)

    def transport(self, state):
        if state in (OuterState.ATTACHED, OuterState.UP):
            return Transport.THROUGH_OUTER
        # Unknown readiness, initial startup and deliberate disconnect never
        # grant direct transport. Only the owner can report an actual loss.
        if state is OuterState.LOST and self.outer_loss == 'direct-inner-only':
            return Transport.DIRECT_INNER_ONLY
        return Transport.BLOCKED


@dataclass(frozen=True)
class PathGeneration:
    """Replace on every rebind, restart, policy edit or transport change."""
    policy: ChainPolicy
    transport: Transport
    generation: str

    def __post_init__(self):
        if not isinstance(self.policy, ChainPolicy) or not isinstance(self.transport, Transport):
            raise ValueError('Unknown chain policy or transport')
        if not isinstance(self.generation, str) or not re.fullmatch('[a-f0-9]{32}', self.generation):
            raise ValueError('Invalid path generation')
        if self.transport is Transport.DIRECT_INNER_ONLY and self.policy.outer_loss == 'block':
            raise ValueError('Direct transport is disabled')

    def permits_internet(self, state, observation):
        if (state not in (OuterState.UP, OuterState.LOST) or self.transport is Transport.BLOCKED
                or self.policy.transport(state) is not self.transport
                or not isinstance(observation, ExitBinding) or observation.path != self):
            return False
        return (observation.exit_group == self.policy.exit_group
                and isinstance(observation.peer, str)
                and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', observation.peer) is not None
                and type(observation.tunnel_index) is int and 1 < observation.tunnel_index < 2**31
                and observation.exclusive is True
                and observation.private_dns is True
                and observation.ipv4_protected is True
                and observation.ipv6_protected is True)


@dataclass(frozen=True, eq=False)
class ExitAssignment:
    """One trusted publication. Even an identical replacement is a new revision."""

    path: PathGeneration
    group: str
    members: frozenset[str]
    tunnel_index: int

    def __post_init__(self):
        if (not isinstance(self.path, PathGeneration) or self.path.transport is Transport.BLOCKED
                or type(self.group) is not str or self.group != self.path.policy.exit_group
                or type(self.members) is not frozenset or not self.members
                or any(type(peer) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}', peer)
                       for peer in self.members)
                or type(self.tunnel_index) is not int or not 1 < self.tunnel_index < 2**31):
            raise ValueError('Expected the active exit group, its members and captured tunnel')

    def allows(self, binding):
        return (type(binding) is ExitBinding and binding.assignment is self
                and binding.path == self.path and binding.exit_group == self.group
                and type(binding.peer) is str and binding.peer in self.members
                and binding.tunnel_index == self.tunnel_index)


@dataclass(frozen=True)
class ExitBinding:
    """Owner evidence. An unsupported address family must be blocked.

    Exclusive means that every possible exit belongs to the selected group,
    including during failover. The peer identifies the current member.
    A route via a shared tunnel device alone is insufficient.
    """
    path: PathGeneration
    exit_group: str
    peer: str
    exclusive: bool
    private_dns: bool
    ipv4_protected: bool
    ipv6_protected: bool
    tunnel_index: int
    assignment: ExitAssignment | None = None
