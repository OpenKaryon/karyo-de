# SPDX-License-Identifier: GPL-3.0-or-later
"""Start a fixed stock service for the authenticated current workspace only."""
import os
from pathlib import Path

from .network_info import namespace, resolver
from .services import host_controller


def activate(peer, registry, store, accounts, *, identifier=None):
    host_controller()
    if registry.store is not store or not store._locked:
        raise PermissionError('Stock service activation requires the owner lock')
    account = peer.verify()
    contexts = list(registry.profiles.values())
    if getattr(registry, 'main', None) is not None:contexts += list(registry.main.entries.values())
    matches = [scope for scope in contexts if not scope.closed and scope.manager.account == account]
    if len(matches) != 1 or accounts.by_uid(account.uid) != account:
        raise PermissionError('No unique managed workspace belongs to this caller')
    scope = matches[0]
    definition = None
    if identifier is not None:
        from .service_declaration import load
        definition = load(identifier)
        if definition.workstation_only and not store.settings(account.name).workstation:
            raise PermissionError('This installed service is restricted to the configured workstation workspace')
    login = scope.login() if getattr(scope, 'is_main', False) else scope.graph.identity.login
    current = scope.manager.sessions.get(login.id)
    if (current is None or current.locked or not current.active
            or (current.id, current.uid, current.name, current.vt) != peer.identity.session):
        raise PermissionError('The service caller is outside its active unlocked workspace')
    value = scope.journal.record(scope.token)
    entry = value.get('main_login', value.get('session', {}))
    if entry.get('stock_clients') is not True:
        raise RuntimeError('Sign out and back in to enable the updated stock client view')
    root = Path('/proc', str(peer.identity.pid), 'root')
    expected = resolver(scope)['directory']
    info = os.stat(root/'run/systemd/resolve')
    if [info.st_dev, info.st_ino] != expected:
        raise PermissionError('The service caller has another resolver view')
    with namespace(path='/proc/' + str(peer.identity.pid) + '/ns/net', expected=scope.network.network.identity):
        scope.verify_consumers()
        stock = (scope.network_service.ensure_stock(definition) if definition is not None
                 else scope.network_service.ensure_stock())
        scope.verify_consumers()
        if peer.verify() != account:raise PermissionError('The stock service caller changed')
        unit = stock.scope.unit.identity
        result = {'version': 1, 'socket': str(stock.scope.socket),
                  'node': list(stock.scope.socket_identity), 'pid': unit.pid,
                  'gid': stock.scope.files.plan.gid}
        if definition is not None:
            from .service_declaration import load
            load(identifier, expected=definition.digest)
            result['service'] = definition.identifier
        return result
