# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only network inspection from captured owners, not provider authority."""
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
import fcntl
import os
from pathlib import Path
import stat
import time

from .credentials import LocalAccounts
from .networks import NetworkError
from .services import host_controller
from .storage import trusted_directory


INSPECTION_SECONDS = 8
INVENTORY_SECONDS = 3


def identity(fd):
    info = os.fstat(fd)
    return info.st_dev, info.st_ino


@contextmanager
def namespace(*, path=None, descriptor=None, expected=None):
    fd = os.dup(descriptor) if descriptor is not None else os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        os.set_inheritable(fd, False)
        if fcntl.ioctl(fd, 0xb703) != 0x40000000:  # NS_GET_NSTYPE / CLONE_NEWNET
            raise NetworkError('The captured context is not a network namespace')
        captured = identity(fd)
        if expected is not None and captured != expected:
            raise NetworkError('The captured network namespace changed')
        yield captured
    finally:
        os.close(fd)


def ready(scope):
    if getattr(scope, 'is_main', False) is not True and (scope.graph is None or scope.graph.closed):
        raise NetworkError('The captured desktop is not running')
    record = scope.journal.record(scope.token)
    if 'cold_network' in record:
        raise NetworkError('The private desktop is waiting for a physical uplink')
    for role in ('dns', 'forwarding', 'session', 'main_login', 'provider',
                 'vpn_chain', 'chain_dns', 'outer_dns', 'inner_dns', 'inner_service', 'activation_bus', 'outer_client'):
        value = record.get(role, {})
        if value.get('pending') is not None or 'refresh' in value:
            raise NetworkError('A desktop transition is still in progress')
    if record.get('pending') is not None or scope.forwarding is None:
        raise NetworkError('The desktop network has no acknowledged forwarding owner')
    scope.verify_consumers()


def application_view(scope):
    # The physical peer is still the forwarding owner. A protected child
    # and its resolver have a separate, independently pinned network.
    from .vpn_chain_uplink import ApplicationNetwork, ChainUplink
    owner = scope.network.network
    record = scope.journal.record(scope.token)
    if 'vpn_chain' not in record and not isinstance(owner, ChainUplink):
        return owner
    target = scope.dns.files.network
    if ('vpn_chain' not in record or not isinstance(owner, ChainUplink)
            or not isinstance(target, ApplicationNetwork) or target.owner is not owner
            or target.domain is not owner.domains.get('apps')
            or owner.roles is None or target.domain.pin is not owner.roles.applications
            or target.identity != target.domain.pin.identity
            or list(target.identity) != record['vpn_chain']['proof']['domains']['apps']
            or list(target.identity) != record['dns']['resolver']['namespace']):
        raise NetworkError('Lost the captured application network')
    return target


def resolver(scope):
    """Pin the existing private directory without traversing application data."""
    files = scope.dns.files
    path = Path(files.plan.runtime_paths[0])
    parent = trusted_directory(path.parent)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                     dir_fd=parent)
    finally:
        os.close(parent)
    try:
        info = os.fstat(fd)
        captured = list(identity(fd))
        expected = scope.journal.record(scope.token)['dns']['resolver']['runtime'][0]
        if (captured != expected or info.st_uid != files.plan.service_uid
                or info.st_gid != files.plan.gid or stat.S_IMODE(info.st_mode) != 0o750):
            raise NetworkError('The private resolver directory identity changed')
        unit = scope.dns.services.resolver.identity
        return {'directory': captured, 'namespace': list(application_view(scope).identity),
                'bus': files.plan.bus_address, 'pid': unit.pid, 'start': unit.start,
                'invocation': unit.invocation}
    finally:
        os.close(fd)


def physical_peer(scope):
    network = scope.network.network
    return {'uid': scope.manager.account.uid, 'profile_token': scope.token,
            'namespace': list(network.identity),
            'host_link': {'name': network.spec.interface, 'index': network.indices[0]},
            'profile_address': network.spec.guest,
            'physical': asdict(scope.forwarding.gateway.physical)}


def describe(peer, registry, store, accounts=None):
    """Inspect only the active caller while holding the host configuration lock.

    The returned JSON is deliberately not a lease and exports no descriptors.
    Managed service startup and cleanup belong to the controller; this
    diagnostic must not authorize route/DNS mutation or privileged execution.
    """
    host_controller()
    if registry.store is not store or not store._locked:
        raise PermissionError('Network inspection requires the owner configuration lock')
    accounts = LocalAccounts() if accounts is None else accounts
    account = peer.verify()
    ownership = store.ownership()
    family = ownership.family(account.name)
    contexts = dict(registry.profiles)
    primary = getattr(registry, 'main', None)
    if primary is not None:contexts.update(primary.entries)
    scopes = []
    for token, scope in contexts.items():
        if scope.manager.account.name in family:
            if token != scope.token or accounts.by_uid(scope.manager.account.uid) != scope.manager.account:
                raise NetworkError('The captured desktop account changed')
            scopes.append(scope)
    selected = [scope for scope in scopes if scope.manager.account == account]
    if ownership.is_child(account.name) or selected:
        if len(selected) != 1:
            raise NetworkError('The current desktop has no unique captured network')
        selected = selected[0]
        if getattr(selected, 'is_main', False) is True:
            owner = selected.login()
            login = selected.manager.sessions.get(owner.id)
            vt = None if login is None else login.vt
        else:
            login = selected.graph.identity.login if selected.graph is not None else None
            vt = getattr(login, 'vt', getattr(selected.graph, 'vt', None))
        if login is None or (login.id, login.uid, login.name, vt) != peer.identity.session:
            raise PermissionError('The captured desktop is not the current login')
        observed = [selected]
    else:
        selected = None
        observed = sorted(scopes, key=lambda scope: scope.manager.account.uid)
    if len(observed) > 16:
        raise NetworkError('The physical peer inventory exceeds the desktop limit')
    deadline = time.monotonic() + INSPECTION_SECONDS
    with ExitStack() as pins:
        for scope in observed:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Network inspection inventory timed out')
            with scope.network.network.command.bounded(min(remaining, INVENTORY_SECONDS)):
                ready(scope)
            pins.enter_context(namespace(descriptor=scope.network.network.fd,
                                         expected=scope.network.network.identity))
        if selected is None:
            current = pins.enter_context(namespace(path='/proc/1/ns/net'))
            private_resolver = None
        else:
            view = application_view(selected)
            current = view.identity
            if view is not selected.network.network:
                pins.enter_context(namespace(descriptor=view.domain.pin.fd, expected=current))
            private_resolver = resolver(selected)
        pins.enter_context(namespace(path='/proc/' + str(peer.identity.pid) + '/ns/net', expected=current))
        result = {'version': 1, 'inspection_only': True,
                  'kind': 'host' if selected is None else 'profile',
                  'uid': account.uid, 'session_id': peer.identity.session[0],
                  'namespace': list(current),
                  'profile_token': None if selected is None else selected.token,
                  'resolver': private_resolver,
                  'physical_peers': [physical_peer(scope) for scope in observed]}
        if peer.verify() != account:
            raise PermissionError('The network inspection caller changed')
        for scope in observed:
            current = dict(registry.profiles)
            if primary is not None:current.update(primary.entries)
            if current.get(scope.token) is not scope:
                raise NetworkError('The captured desktop lifetime changed')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Network inspection verification timed out')
            with scope.network.network.command.bounded(min(remaining, INVENTORY_SECONDS)):
                ready(scope)
        if selected is not None and (application_view(selected) is not view or resolver(selected) != private_resolver):
            raise NetworkError('The private resolver changed during inspection')
        return result
