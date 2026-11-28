# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the context's ordinary, non-persistent NM base connection."""
import json
import re
import uuid

from .services import ServiceError


def uplink_uuid(scope):
    # A connection identifier, never authority to select a namespace or bus.
    return str(uuid.UUID(hex=scope.network.spec.token))


def prepare_uplink(scope):
    spec, seed = scope.network.spec, scope.files.plan.seed
    identity = uplink_uuid(scope)
    existing = scope.nmcli('--terse', '--fields', 'UUID', 'connection', 'show').splitlines()
    if identity in existing:
        raise ServiceError('An unrelated connection occupies the generated uplink identity')
    scope.nmcli('connection', 'add', 'save', 'no', 'type', 'ethernet', 'ifname', 'eth0',
                'con-name', 'Karyo uplink', 'connection.uuid', identity,
                'connection.autoconnect', 'no', 'ipv4.method', 'manual',
                'ipv4.addresses', spec.guest + '/30', 'ipv4.gateway', spec.host,
                'ipv4.dns', ','.join(seed.servers), 'ipv4.dns-search', ','.join(seed.search),
                'ipv6.method', 'disabled')
    scope.nmcli('connection', 'up', 'uuid', identity)
    active = scope.nmcli('--terse', '--fields', 'UUID,DEVICE', 'connection', 'show', '--active').splitlines()
    if identity + ':eth0' not in active:
        raise ServiceError('The generated base connection did not activate on its captured uplink')
    if not uplink_flags(scope) & 1:
        raise ServiceError('The generated uplink was unexpectedly saved as a persistent connection')


def uplink_flags(scope):
    scope.verify()
    command = scope.network.command
    prefix = ('/usr/bin/busctl', '--address=' + scope.files.plan.bus_address, '--json=short', '--timeout=2s')
    value = json.loads(command.run(*prefix, 'call', 'org.freedesktop.NetworkManager',
        '/org/freedesktop/NetworkManager/Settings', 'org.freedesktop.NetworkManager.Settings',
        'GetConnectionByUuid', 's', uplink_uuid(scope)))
    if (value.get('type') != 'o' or not isinstance(value.get('data'), list) or len(value['data']) != 1
            or re.fullmatch(r'/org/freedesktop/NetworkManager/Settings/[0-9]+', value['data'][0]) is None):
        raise ServiceError('Invalid generated uplink connection object')
    flags = json.loads(command.run(*prefix, 'get-property', 'org.freedesktop.NetworkManager', value['data'][0],
                                  'org.freedesktop.NetworkManager.Settings.Connection', 'Flags'))
    if flags.get('type') != 'u' or type(flags.get('data')) is not int:
        raise ServiceError('Invalid generated uplink persistence flags')
    scope.verify()
    return flags['data']


def refresh_uplink_dns(scope):
    """Keep the generated NM profile and applied connection at the owned seed.

    Resolved alone is insufficient: NM republishes its applied DNS after VPN
    removal. Reapply the existing base, without deactivating it or any VPN. The
    applied values also detect interruption after the temporary profile update.
    """
    from .dns import DNSSeed
    seed = scope.files.plan.seed
    if not isinstance(seed, DNSSeed) or seed.physical is None:
        return False
    scope.verify()
    if not uplink_flags(scope) & 1:
        raise ServiceError('The generated uplink is no longer a temporary connection')
    identity = uplink_uuid(scope)
    command = scope.network.command
    prefix = ('/usr/bin/env', 'DBUS_SYSTEM_BUS_ADDRESS=' + scope.files.plan.bus_address,
              '/usr/bin/nmcli', '--wait', '5', '--escape', 'no')
    def nm(*arguments):
        return command.run(*prefix, *arguments)
    active = nm('--terse', '--fields', 'UUID,DEVICE', 'connection', 'show', '--active').splitlines()
    if identity + ':eth0' not in active:
        raise ServiceError('DNS refresh requires the active generated uplink')
    def profile(field):
        value = nm('--get-values', field, 'connection', 'show', 'uuid', identity).strip()
        return tuple(item.strip() for item in value.split(',') if item.strip())
    def applied(field):
        return tuple(nm('--get-values', field, 'device', 'show', 'eth0').split())
    settings = (profile('ipv4.dns'), profile('ipv4.dns-search'))
    desired = seed.servers, seed.search
    current = applied('IP4.DNS'), applied('IP4.SEARCHES')
    changed = settings != desired or current != desired
    if settings != desired:
        nm('connection', 'modify', '--temporary', 'uuid', identity,
           'ipv4.dns', ','.join(seed.servers), 'ipv4.dns-search', ','.join(seed.search))
    if changed:
        nm('device', 'reapply', 'eth0')
        if (applied('IP4.DNS'), applied('IP4.SEARCHES')) != desired:
            raise ServiceError('The generated uplink DNS was not applied')
    scope.verify()
    return changed


def refresh_desktop_uplink(desktop):
    """Legacy resolver-only desktops have no NM connection to synchronize."""
    owner = getattr(desktop, 'network_service', None)
    if owner is None:
        return False
    owner.verify()
    # This is separate from the shorter physical route transition budget.
    with owner.scope.network.command.bounded(8):
        changed = refresh_uplink_dns(owner.scope)
    owner.verify()
    return changed
