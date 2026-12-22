# SPDX-License-Identifier: GPL-3.0-or-later
"""Generated launch inputs for a protected child. Never an IPC payload."""
from dataclasses import asdict, replace
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import json
import os

from .chain_start import ChainLaunch
from .chain_worker import OuterPackage
from .journal import unique_object
from .model import MAX_CONFIG_BYTES, account_name, root_file
from .networks import NetworkError
from .service_declaration import load_inner
from .storage import atomic_write, trusted_directory
from .switching import ProviderUnavailable
from .underlay import discover_underlay
from .vpn_chain_dns import ChainDNS
from .vpn_chain_topology import ChainSubnets


def _owner(store, account):
    if not store._locked or os.geteuid() != 0:
        raise PermissionError('Missing configuration lock')
    owner = store.ownership().owner(account.name)
    if owner == account.name:
        raise ProviderUnavailable()
    return owner


def _encode(owner, plan, settings, reserved=None):
    # Reconstruct a single canonical schema. Never persist an interface,
    # physical route, service socket, argv or previous permission.
    if plan.mark is not None or not plan.outer_digest or not plan.inner_digest:
        raise ValueError('Two installed services and a user-bound carrier are required')
    fields = {
        'schema': 1, 'owner': owner, 'account': asdict(plan.account), 'policy': asdict(plan.policy),
        'workstation': settings.workstation,
        'inner_sha256': plan.inner_digest, 'outer_sha256': plan.outer_digest,
        'links': {name: str(net) for name, net in vars(plan.nets).items() if net is not None},
        'dns': {'zone': plan.dns.zone, 'upstream': str(plan.dns.upstream),
                'records': [[name, str(address)] for name, address in plan.dns.records]},
        'recovery': [[proto, str(address), port] for proto, address, port in plan.endpoints],
    }
    if settings.next_outer_loss:
        # A selectable inventory reserves the same direct link for both
        # policies. A strict launch never materializes it in the topology.
        direct = plan.nets.direct or reserved
        if direct is None or (reserved is not None and direct != reserved):
            raise ValueError('Missing or inconsistent direct transport reservation')
        # Validate both full topologies, including endpoint collisions.
        for mode, link in (('block', None), ('direct-inner-only', direct)):
            replace(plan, policy=replace(plan.policy, outer_loss=mode),
                    nets=replace(plan.nets, direct=link))
        fields['schema'] = 2
        fields['policy']['outer_loss'] = ['block', 'direct-inner-only']
        fields['links']['direct'] = str(direct)
    elif reserved is not None:
        raise ValueError('A fixed plan cannot reserve a second mode')
    data = (json.dumps(fields, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')
    if len(data) > MAX_CONFIG_BYTES:
        raise ValueError('Launch inventory exceeds the configuration limit')
    return data


def _read(store, account):
    fd = trusted_directory(store.configuration / 'chain-launch.d')
    try:
        return root_file(account_name(account.name) + '.json', dir_fd=fd, private=True).encode()
    finally:
        os.close(fd)


def check_declarations(policy, workstation, inner_digest, outer_digest):
    service = load_inner(policy.inner, expected=inner_digest)
    if service.workstation_only and not workstation:
        raise ProviderUnavailable()
    OuterPackage.load(policy.outer, outer_digest)


def _packages(plan, settings):
    check_declarations(plan.policy, settings.workstation, plan.inner_digest, plan.outer_digest)


def install(store, plan, *, direct_link=None):
    """Provision under the store lock, after the account and declarations exist."""
    owner = _owner(store, plan.account)
    settings = store.settings(plan.account.name)
    if settings.vpn_chain != plan.policy:
        raise ProviderUnavailable()
    data = _encode(owner, plan, settings, direct_link)
    _packages(plan, settings)
    fd = trusted_directory(store.configuration / 'chain-launch.d', create=True)
    try:
        atomic_write(fd, account_name(plan.account.name) + '.json', data, mode=0o600)
    finally:
        os.close(fd)


def _decode(store, account, settings):
    owner = _owner(store, account)
    data = _read(store, account)
    row = json.loads(data, object_pairs_hook=unique_object)
    dns = row['dns']
    links = row['links']
    if not isinstance(links, dict) or set(links) - {'physical', 'carrier', 'applications', 'direct'}:
        raise ProviderUnavailable()
    nets = ChainSubnets(**{key: IPv4Network(value) for key, value in links.items()})
    reserved = nets.direct if settings.next_outer_loss else None
    if settings.next_outer_loss and settings.vpn_chain.outer_loss == 'block':
        nets = replace(nets, direct=None)
    view = ChainDNS(dns['zone'], IPv4Address(dns['upstream']),
                    tuple((name, IPv4Address(ip)) for name, ip in dns['records']))
    endpoints = tuple((proto, IPv4Address(ip), port) for proto, ip, port in row['recovery'])
    plan = ChainLaunch(account, settings.vpn_chain, nets, view, endpoints,
                       inner_digest=row['inner_sha256'], outer_digest=row['outer_sha256'])
    # Compare every byte, including account, current family, policy, field
    # types and schema. An installed file cannot override any of these.
    if data != _encode(owner, plan, settings, reserved):
        raise ProviderUnavailable()
    _packages(plan, settings)
    return plan, data, reserved


def _load(store, account, settings):
    plan, data, reserved = _decode(store, account, settings)
    current = replace(plan, physical=discover_underlay(), inventory_digest=sha256(data).hexdigest())
    # Check that the spare link still fits the discovered uplink.
    if reserved and not current.nets.direct:
        replace(current, policy=replace(current.policy, outer_loss='direct-inner-only'),
                nets=replace(current.nets, direct=reserved))
    return current


def schedule(store, caller, mode, confirm):
    """Only a newly authenticated local child can edit its own next login."""
    if mode not in ('block', 'direct-inner-only'):
        raise ValueError('Unsupported loss policy')
    with store.locked():
        _owner(store, caller)
        settings = store.settings(caller.name)
        if not settings.next_outer_loss:
            raise ProviderUnavailable()
        try:
            _decode(store, caller, settings)
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            raise ProviderUnavailable() from None
        if confirm() != caller:
            raise PermissionError('The active workspace changed')
        store.save_settings(caller.name, replace(settings, next_outer_loss=mode))
        return {'user': caller.name, 'current': settings.vpn_chain.outer_loss, 'next': mode}


def prepare_login(registry, account, settings):
    """Called under the owner lock only after excluding live and retained logins."""
    if not settings.next_outer_loss or settings.next_outer_loss == settings.vpn_chain.outer_loss:
        return settings
    store = registry.store
    _owner(store, account)
    if store.settings(account.name) != settings:
        raise ProviderUnavailable()
    target = replace(settings, vpn_chain=replace(settings.vpn_chain, outer_loss=settings.next_outer_loss))
    try:
        # Do not consume a choice for a fixture or a retired declaration.
        _decode(store, account, target)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise ProviderUnavailable() from None
    store.save_settings(account.name, target)
    return target


def require_current(store, plan):
    if plan.inventory_digest is None:
        return
    try:
        owner = _owner(store, plan.account)
        settings = store.settings(plan.account.name)
        data = _read(store, plan.account)
        if settings.vpn_chain != plan.policy or sha256(data).hexdigest() != plan.inventory_digest:
            raise ProviderUnavailable()
        reserved = IPv4Network(json.loads(data)['links']['direct']) if settings.next_outer_loss else None
        if data != _encode(owner, plan, settings, reserved):
            raise ProviderUnavailable()
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise ProviderUnavailable() from None


def select(registry, account, settings):
    """Rebuild installed plans on every cold start, including after logout."""
    plans = registry.chain_plans
    plan = plans.get(account.uid)
    if plan is not None and type(plan) is not ChainLaunch:
        raise ProviderUnavailable()
    if plan is not None and plan.inventory_digest is None:
        # An in-process supervisor may own a transient, isolated topology.
        if settings.next_outer_loss or plan.account != account or plan.policy != settings.vpn_chain:
            raise ProviderUnavailable()
        return plan
    plans.pop(account.uid, None)
    try:
        plan = _load(registry.store, account, settings)
        require_current(registry.store, plan)
    except (OSError, NetworkError, ValueError, TypeError, KeyError, RecursionError):
        raise ProviderUnavailable() from None
    plans[account.uid] = plan
    return plan
