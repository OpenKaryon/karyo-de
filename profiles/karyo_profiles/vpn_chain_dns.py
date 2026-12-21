# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a closed local peer zone for the application namespace.

Only the service owner obtains the authenticated peer inventory and verifies
its addresses against the service resolver. No application query is relayed
to a process with access to the carrier or direct recovery link.
"""
from dataclasses import dataclass
from ipaddress import IPv4Address
import re


def _domain(value):
    if (type(value) is not str or not 1 <= len(value) <= 253
            or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                   for label in value.split('.'))):
        raise ValueError('Invalid private DNS name')
    return value


def _address(value):
    if (type(value) is not IPv4Address or value.is_unspecified or value.is_loopback
            or value.is_link_local or value.is_multicast or value.is_reserved or value.packed[0] == 0):
        raise ValueError('Invalid workspace DNS address')
    return value


@dataclass(frozen=True)
class ChainDNS:
    """Immutable dnsmasq input. Supply over stdin in the application network."""

    zone: str
    upstream: IPv4Address
    records: tuple

    def __post_init__(self):
        if ('.' not in _domain(self.zone) or self.zone.endswith(('.arpa', '.localhost', '.local'))
                or self.zone.split('.')[-1].isdigit()):
            raise ValueError('Expected a dedicated peer DNS suffix')
        _address(self.upstream)
        if type(self.records) is not tuple or len(self.records) > 4096:
            raise ValueError('Invalid DNS inventory size')
        names = set()
        for row in self.records:
            if type(row) is not tuple or len(row) != 2:
                raise ValueError('Invalid DNS record')
            name, address = row
            if (not _domain(name).endswith('.' + self.zone) or name in names
                    or _address(address) == self.upstream):
                raise ValueError('Ambiguous or out-of-zone peer')
            names.add(name)

    def configuration(self):
        # Exclude host settings, implicit upstreams, single-label forwarding
        # and reverse lookups for the private zone. Disable stale cache hits.
        lines = [
            'no-resolv', 'no-hosts', 'no-poll', 'bind-interfaces', 'listen-address=127.0.0.1',
            'domain-needed', 'bogus-priv', 'cache-size=0', 'local-ttl=0',
            f'local=/{self.zone}/', f'server={self.upstream}',
        ]
        for name, address in sorted(self.records):
            lines.append(f'host-record={name},{address}')
        for address in sorted({address for _, address in self.records}):
            lines.append(f'local=/{address.reverse_pointer}/')
        return ('\n'.join(lines) + '\n').encode('ascii')
