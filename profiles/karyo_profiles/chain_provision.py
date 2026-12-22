# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind a root-only installation input to a newly allocated child account."""
from dataclasses import dataclass, replace
from ipaddress import IPv4Address, IPv4Network
import json
import os
import re

from . import chain_inventory as inventory
from .chain_start import ChainLaunch
from .forwarding import PRIVATE_POOL
from .journal import unique_object
from .model import MAX_CONFIG_BYTES, account_name, root_file
from .storage import atomic_write, trusted_directory
from .vpn_chain_dns import ChainDNS
from .vpn_chain_recovery import validate_endpoints
from .vpn_chain_topology import ChainSubnets


def _address(text):
    if type(text) is not str:
        raise ValueError('Expected an IPv4 string')
    return IPv4Address(text)


def _rows(rows, size):
    if type(rows) is not list or any(type(row) is not list or len(row) != size for row in rows):
        raise ValueError('Invalid launch inventory entries')
    return rows


@dataclass(frozen=True)
class ChainSeed:
    links: ChainSubnets
    dns: ChainDNS
    endpoints: tuple
    inner_digest: str
    outer_digest: str

    @classmethod
    def parse(cls, raw):
        if type(raw) is not bytes or len(raw) > MAX_CONFIG_BYTES:
            raise ValueError('Expected a bounded launch seed')
        try:
            row = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_object)
            if (type(row) is not dict or set(row) != {'schema', 'links', 'dns', 'recovery',
                                                       'inner_sha256', 'outer_sha256'}
                    or type(row['schema']) is not int or row['schema'] != 1):
                raise ValueError
            links, dns = row['links'], row['dns']
            if (type(links) is not dict or set(links) != {'physical', 'carrier', 'applications', 'direct'}
                    or any(type(s) is not str or str(IPv4Network(s)) != s for s in links.values())
                    or type(dns) is not dict or set(dns) != {'zone', 'upstream', 'records'}):
                raise ValueError
            return cls(ChainSubnets(**{key: IPv4Network(s) for key, s in links.items()}),
                       ChainDNS(dns['zone'], _address(dns['upstream']),
                                tuple((name, _address(ip)) for name, ip in _rows(dns['records'], 2))),
                       tuple((proto, _address(ip), port) for proto, ip, port in _rows(row['recovery'], 3)),
                       row['inner_sha256'], row['outer_sha256'])
        except (ValueError, KeyError, TypeError, RecursionError):
            raise ValueError('Invalid protected workspace launch seed') from None

    def __post_init__(self):
        if (type(self.links) is not ChainSubnets or self.links.direct is None or type(self.dns) is not ChainDNS
                or any(type(value) is not str or not re.fullmatch('[a-f0-9]{64}', value)
                       for value in (self.inner_digest, self.outer_digest))):
            raise ValueError('Incomplete protected workspace launch seed')
        # Validate endpoint syntax before account allocation. The actual
        # transport identity is bound by ChainLaunch after UID assignment.
        validate_endpoints(self.links.physical[2], self.endpoints)
        destinations = {self.dns.upstream, *(ip for _, ip in self.dns.records), *(ip for _, ip, _ in self.endpoints)}
        if any(net.overlaps(PRIVATE_POOL) or any(ip in net for ip in destinations)
               for net in vars(self.links).values()):
            raise ValueError('Workspace links overlap reserved addresses')

    def check_packages(self, policy, workstation):
        inventory.check_declarations(policy, workstation, self.inner_digest, self.outer_digest)

    def bind(self, store, account, settings):
        policy = settings.vpn_chain
        nets = self.links if policy.outer_loss == 'direct-inner-only' else replace(self.links, direct=None)
        plan = ChainLaunch(account, policy, nets, self.dns, self.endpoints,
                           inner_digest=self.inner_digest, outer_digest=self.outer_digest)
        data = inventory._encode(inventory._owner(store, account), plan, settings, self.links.direct)
        return FreshInventory(account_name(account.name) + '.json', data)


def require_available(store, name):
    if not store._locked:
        raise PermissionError('Missing configuration lock')
    fd = trusted_directory(store.configuration / 'chain-launch.d', create=True)
    try:
        try:
            os.stat(account_name(name) + '.json', dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            return
        raise FileExistsError('Refusing to adopt a previous workspace inventory')
    finally:
        os.close(fd)


def verify_installed(store, account, settings, seed=None):
    if not settings.next_outer_loss or store.settings(account.name) != settings:
        raise ValueError('Missing protected workspace settings')
    _, data, _ = inventory._decode(store, account, settings)
    if seed is not None and seed.bind(store, account, settings).data != data:
        raise ValueError('Installed launch inputs changed during provisioning')


@dataclass(frozen=True)
class FreshInventory:
    filename: str
    data: bytes

    def publish(self, store):
        if not store._locked:
            raise PermissionError('Missing configuration lock')
        fd = trusted_directory(store.configuration / 'chain-launch.d', create=True)
        try:
            require_available(store, self.filename.removesuffix('.json'))
            atomic_write(fd, self.filename, self.data, mode=0o600)
        finally:
            os.close(fd)

    def rollback(self, store):
        if not store._locked:
            raise PermissionError('Missing configuration lock')
        fd = trusted_directory(store.configuration / 'chain-launch.d')
        try:
            if root_file(self.filename, dir_fd=fd, private=True).encode() != self.data:
                raise ValueError('Workspace inventory changed during provisioning')
            os.unlink(self.filename, dir_fd=fd)
            os.fsync(fd)
        finally:
            os.close(fd)
