# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch only the registered carrier of the active child login."""
import os

from .chain_inventory import require_current
from .network_info import application_view, namespace, ready, resolver
from .services import host_controller
from .switching import ProviderUnavailable


def activate(peer, registry, accounts):
    host_controller()
    store = registry.store
    if not store._locked:
        raise PermissionError('Missing workspace owner lock')
    account = peer.verify()
    plan = registry.chain_plans.get(account.uid)
    if plan is None or plan.account != account or not plan.inventory_digest:
        raise ProviderUnavailable()
    matches = [child for child in registry.profiles.values()
               if not child.closed and child.manager.account == account]
    if len(matches) != 1:
        raise PermissionError('Expected one active protected child')
    child = matches[0]
    if (child.chain_forwarder is None or child.outer_client is not None
            or child.graph is None or not child.graph.entered):
        raise ProviderUnavailable()
    login = child.graph.identity.login
    target = application_view(child)
    directory = resolver(child)['directory']

    def check():
        require_current(store, plan)
        session = child.manager.sessions.get(login.id)
        node = os.stat('/proc/' + str(peer.identity.pid) + '/root/run/systemd/resolve')
        if (registry.profiles.get(child.token) is not child or child.closed
                or child.token in registry.deferred or child.token in registry.returned
                or registry.chain_plans.get(account.uid) is not plan
                or session is None or session.locked or not session.active
                or (session.id, session.uid, session.name, session.vt) != peer.identity.session
                or session.id != login.id or child.graph.identity.login != login
                or session.uid != account.uid or session.name != account.name
                or accounts.by_uid(account.uid) != account
                or [node.st_dev, node.st_ino] != directory or resolver(child)['directory'] != directory
                or application_view(child) is not target):
            raise PermissionError('Workspace activation context changed')
        with namespace(path='/proc/' + str(peer.identity.pid) + '/ns/net', expected=target.identity):
            ready(child)
        if peer.verify() != account:
            raise PermissionError('Workspace activation caller changed')

    check()
    from .worker_service import DesktopWorkers
    producer = DesktopWorkers.for_outer(registry, child, plan.outer_digest)
    try:
        # Worker authorization is a separate interactive operation. The host
        # can dispatch it only after returning from this request.
        check()
        producer.outer.current()
    except BaseException:
        producer.outer.close()
        raise
    return {'version': 1, 'started': True}
