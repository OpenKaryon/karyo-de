# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only presentation of this real UID's owner and workspace."""
import json
import os
import sys
from .credentials import LocalAccounts
from .storage import ConfigStore


def caption(store, accounts, name):
    owner = store.ownership().owner(name)
    fallback = 'Home' if name == owner else accounts.caption(name)
    return store.workspace_name(name, fallback)


def current(*, store=None, accounts=None, uid=None):
    store = ConfigStore() if store is None else store
    accounts = LocalAccounts() if accounts is None else accounts
    account = accounts.by_uid(os.getuid() if uid is None else uid)
    owner = accounts.account(store.ownership().owner(account.name))
    return {'owner': owner.name, 'workspace': account.name,
            'label': caption(store, accounts, account.name), 'home': account.home}


def main():
    if sys.argv[1:] not in ([], ['--prompt']):
        return 2
    try:
        value = current()
        if sys.argv[1:]:
            print(value['owner'] + '\t' + value['label'])
        else:
            print(json.dumps(value))
        return 0
    except (OSError, ValueError, RuntimeError):
        print('Workspace presentation is unavailable', file=sys.stderr)
        return 1
