# SPDX-License-Identifier: GPL-3.0-or-later
"""Own the network side of a chained workspace for one controller lifetime.

The regular host gateway sees a single ProfileNetwork. That network is
dedicated to forwarding. Only its three child namespaces may have consumers.
Stop the consumers before releasing domains, then close host forwarding
before closing the underlying profile. An uncertain lifetime stays retained.
"""
from dataclasses import dataclass
import os
import time

from .chain_edits import ExitEdits
from .networks import NetworkError, NetworkRetained, ProfileNetwork, pin_namespace
from .vpn_chain_kernel import InnerWatch, NetworkPin
from .vpn_chain_topology import ChainNetworks, _links, _native


@dataclass(frozen=True)
class ChainDomain:
    name: str
    pin: NetworkPin

    @property
    def path(self):
        return '/run/netns/' + self.name

    def verify(self):
        fd, observed = pin_namespace(self.name)
        os.close(fd)
        if observed != self.pin.identity:
            raise NetworkError('The workspace network was replaced')
        with self.pin.checked():
            pass


def _forwarding(physical, ports):
    table = 'inet karyo_chain_uplink'
    batch = (
        f'create table {table}\n'
        f'create chain {table} input {{ type filter hook input priority -10; policy drop; }}\n'
        f'create chain {table} output {{ type filter hook output priority -10; policy drop; }}\n'
        f'create chain {table} forward {{ type filter hook forward priority -10; policy drop; }}\n'
        f'create chain {table} nat {{ type nat hook postrouting priority srcnat; policy accept; }}\n'
    )
    for index, source in ports:
        direction = f'meta iif {index} meta oif {physical} ip saddr {source}'
        batch += (
            f'add rule {table} forward {direction} meta l4proto {{ tcp, udp }} accept\n'
            f'add rule {table} forward meta iif {physical} meta oif {index} ip daddr {source} '
            'ct state { established, related } accept\n'
            f'add rule {table} nat {direction} masquerade\n'
        )
    return batch.encode('ascii')


def _port(row):
    if row.get('linkinfo', {}).get('info_kind') != 'veth' or 'master' in row:
        raise NetworkError('Unexpected workspace uplink device')
    return row['ifindex'], row['link_index'], row['address']


class ChainUplink(ProfileNetwork):
    """Keep regular profile link checks while admitting only captured downstream pairs."""

    def __init__(self, store, spec, command=None):
        super().__init__(store, spec, command)
        self.domains = {}
        self.ports = {}
        self.application_pair = None
        self.roles = self.controller = self.inner_watch = None
        self.started = self.retired = False
        self.uncertain = False

    def _verify_contents(self, links, base):
        if self.contents is not None or set(links) != base | self.ports.keys():
            raise NetworkError('Unexpected objects on the dedicated workspace uplink')
        for name, signature in self.ports.items():
            if signature != _port(links[name]):
                raise NetworkError('The downstream link was replaced')

    def _claim(self, role):
        name = self.name + '-' + role
        self._ip('netns', 'add', name)
        fd, identity = pin_namespace(name)
        self.domains[role] = ChainDomain(name, NetworkPin(fd, identity))

    def verify(self):
        super().verify()
        for domain in self.domains.values():
            domain.verify()

    def attach(self, policy, nets, endpoints, *, uid=None, mark=None):
        self.verify()
        self._empty()
        if self.started:
            raise NetworkError('The upstream lifetime has already been used')
        if any(net is not None and net.overlaps(self.spec.subnet)
               for net in (nets.physical, nets.direct, nets.carrier, nets.applications)):
            raise ValueError('The chain overlaps the upstream profile link')
        self.started = True
        self.uncertain = True
        try:
            for role in ('outer', 'inner', 'apps'):
                self._claim(role)
            upstream = NetworkPin(self.fd, self.identity)
            self.roles = ChainNetworks(upstream, *(self.domains[role].pin for role in ('outer', 'inner', 'apps')))
            edits = ExitEdits(self.store, self.spec.uid)
            self.controller, initial = self.roles.start(policy, nets, endpoints, uid=uid, mark=mark, edits=edits)
            links = _links(upstream)
            peers = [('outer', self.roles.outer, nets.physical[2])]
            if nets.direct is not None:
                peers.append(('service', self.roles.inner, nets.direct[2]))
            ports = []
            for name, pin, address in peers:
                local = _port(links[name])
                if local[:2] != _port(_links(pin)['eth0'])[:2][::-1]:
                    raise NetworkError('Uplink peer identity changed')
                self.ports[name] = local
                ports.append((local[0], address))
            self.application_pair = _application_pair(self.roles)
            self.verify()
            upstream._write(_forwarding(self.indices[1], ports))
            _native(upstream, '/usr/bin/tee', '/proc/sys/net/ipv4/ip_forward', data=b'1\n')
            self.uncertain = False
            return self.controller, initial
        except BaseException as error:
            if self.controller is not None:
                self.controller.retire()
            raise NetworkRetained(self) from error

    def watch_inner(self, path, pidfd):
        self._guard()
        if self.uncertain or self.retired or self.controller is None or self.inner_watch is not None:
            raise NetworkError('Unexpected inner daemon binding')
        self.inner_watch = InnerWatch(self.controller, path, pidfd)

    def close_watch(self):
        if self.inner_watch is not None:
            self.inner_watch.close()
            self.inner_watch = None

    def retire(self):
        """Close access even while consumers still hold the domain handles."""
        self._guard()
        if self.retired:
            return
        if self.uncertain or self.controller is None:
            raise NetworkRetained(self)
        self.uncertain = True
        self.controller.retire()
        self.close_watch()
        self.retired = True
        self.uncertain = False

    def _drain_ports(self):
        # Linux releases an unreferenced netns asynchronously. Do not remove
        # any device by name, and reject a replaced link during the wait.
        deadline = time.monotonic() + 3
        while self.ports:
            self._verify_namespace()
            links = self._inventory(inside=True)
            if set(links) - {'lo', 'eth0'} - self.ports.keys():
                raise NetworkError('Unexpected device during gateway retirement')
            for name in tuple(self.ports):
                if name not in links:
                    del self.ports[name]
                elif self.ports[name] != _port(links[name]):
                    raise NetworkError('Gateway port identity changed during retirement')
            if self.ports:
                if time.monotonic() >= deadline:
                    raise NetworkError('Workspace links are still referenced')
                time.sleep(.05)

    def detach(self):
        """Only after the caller has stopped all services and app scopes."""
        self.retire()
        if self.uncertain:
            raise NetworkRetained(self)
        self.verify()
        if not self.domains:
            return
        self._empty()
        for domain in self.domains.values():
            if self._ip('netns', 'pids', domain.name).strip():
                raise NetworkError('Workspace consumers are still running')
        self.uncertain = True
        try:
            for role in ('apps', 'inner', 'outer'):
                if role not in self.domains:
                    continue  # An acknowledged removal recovered from the journal.
                domain = self.domains[role]
                domain.verify()
                self._ip('netns', 'delete', domain.name)
                os.close(domain.pin.fd)
                del self.domains[role]
            self._drain_ports()
            self.verify()
            self.uncertain = False
        except BaseException as error:
            raise NetworkRetained(self) from error

    def close(self):
        if self.uncertain or self.domains or self.ports:
            raise NetworkRetained(self)
        super().close()


def _application_pair(roles):
    clients = _links(roles.applications)
    service = _links(roles.inner)
    if set(clients) != {'lo', 'eth0'} or 'apps' not in service:
        raise NetworkError('Unexpected application network inventory')
    local, peer = _port(clients['eth0']), _port(service['apps'])
    if local[:2] != peer[:2][::-1]:
        raise NetworkError('The application gateway is not paired')
    return local, peer


class TransportNetwork:
    """Borrow exactly one non-application role for an owned transport service."""

    def __init__(self, owner, role, *, draining=False):
        if (not isinstance(owner, ChainUplink) or role not in ('outer', 'inner')
                or owner.roles is None or role not in owner.domains):
            raise NetworkError('Missing transport network')
        self.owner, self.role = owner, role
        self.domain = owner.domains[role]
        self.store, self.spec, self.command = owner.store, owner.spec, owner.command
        self.name, self.path = self.domain.name, self.domain.path
        self.identity = self.domain.pin.identity
        if draining:
            if not owner.retired or owner.controller is not None:
                raise NetworkError('Transport recovery requires a quarantined uplink')
            self.verify()
        else:
            self.check_admission()

    def verify(self):
        self.owner.verify()
        if (self.owner.uncertain or self.owner.domains.get(self.role) is not self.domain
                or self.domain.pin is not getattr(self.owner.roles, self.role)
                or self.name != self.spec.name + '-' + self.role
                or self.path != self.domain.path or self.identity != self.domain.pin.identity):
            raise NetworkError('Lost the captured transport network')

    def check_admission(self):
        self.verify()
        if self.owner.retired or self.owner.controller is None:
            raise NetworkError('The workspace transport has retired')
        self.owner.controller.check_admission()

    def _ip(self, *args):
        if args != ('netns', 'pids', self.name):
            raise NetworkError('Only transport consumer inspection is available')
        self.verify()
        return self.owner._ip(*args)

    def _empty(self):
        if self._ip('netns', 'pids', self.name).strip():
            raise NetworkError('The workspace transport network is busy')


class ApplicationNetwork:
    """Borrow the captured consumer network. Only the uplink owner may remove it."""

    def __init__(self, owner):
        self._bind(owner)
        self.check_admission()

    @classmethod
    def draining(cls, owner):
        if not owner.retired or owner.controller is not None:
            raise NetworkError('Only a quarantined gateway can recover application observers')
        view = cls.__new__(cls)
        view._bind(owner)
        view.verify()
        return view

    def _bind(self, owner):
        if (not isinstance(owner, ChainUplink) or owner.roles is None
                or owner.application_pair is None or 'apps' not in owner.domains):
            raise NetworkError('No captured application network')
        self.owner = owner
        self.domain = owner.domains['apps']
        self.store, self.spec, self.command = owner.store, owner.spec, owner.command
        self.name, self.path = self.domain.name, self.domain.path
        self.identity = self.domain.pin.identity

    def verify(self):
        # Also used while draining services after both gates were revoked.
        self.owner.verify()
        if (self.owner.uncertain or self.owner.domains.get('apps') is not self.domain
                or self.domain.pin is not self.owner.roles.applications
                or self.name != self.spec.name + '-apps' or self.path != self.domain.path
                or self.identity != self.domain.pin.identity
                or self.owner.application_pair != _application_pair(self.owner.roles)):
            raise NetworkError('Lost the captured application network')

    def check_admission(self):
        self.verify()
        if self.owner.retired or self.owner.controller is None:
            raise NetworkError('The workspace has retired')
        self.owner.controller.check_admission()

    def _ip(self, *args):
        if args != ('netns', 'pids', self.name):
            raise NetworkError('Only application consumer inspection is available')
        self.verify()
        return self.owner._ip(*args)

    def _empty(self):
        if self._ip('netns', 'pids', self.name).strip():
            raise NetworkError('The workspace application network is busy')
