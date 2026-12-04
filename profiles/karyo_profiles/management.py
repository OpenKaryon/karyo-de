# SPDX-License-Identifier: GPL-3.0-or-later
"""User creation and cosmetic workspace names, independent of runtime identities."""
import os
from dataclasses import replace

from .credentials import LocalAccounts
from .model import DesktopSettings, Ownership, account_name, label
from .provision import AccountProvisioner, CreationError, LocalBackend


class WorkspaceNames:
    def __init__(self, store, accounts=None):
        self.store = store
        self.accounts = accounts if accounts is not None else LocalAccounts()

    def rename(self, caller_uid, name, caption):
        name, caption = account_name(name), label(caption)
        with self.store.locked():
            caller = self.accounts.by_uid(caller_uid)
            if name not in self.store.ownership().family(caller.name):
                raise PermissionError("Only your own workspaces can be renamed")
            self.accounts.account(name)
            self.store.save_workspace_name(name, caption)
        return {"user": name, "label": caption}


    def options(self, caller_uid, name, on_leave):
        name = account_name(name)
        with self.store.locked():
            caller = self.accounts.by_uid(caller_uid)
            ownership = self.store.ownership()
            if name not in ownership.family(caller.name):
                raise PermissionError("Only your own workspace options can be changed")
            if on_leave == "close" and not ownership.is_child(name):
                raise ValueError("The main workspace must be signed out through the login manager")
            self.accounts.account(name)
            value = replace(self.store.settings(name), on_leave=on_leave)
            self.store.save_settings(name, value)
        return {"user": name, "on_leave": value.on_leave}


class UserProvisioner:
    """Called only behind the fixed auth_admin user-add polkit entry."""
    def __init__(self, store, backend=None):
        self.store = store
        self.backend = backend if backend is not None else LocalBackend()

    def add(self, caller_uid, caption, *, name, password, administrator=False):
        if os.geteuid() != 0:
            raise PermissionError("User creation requires the administrator helper")
        caption = label(caption)
        if not isinstance(name, str) or not name:
            raise ValueError('A new user requires an explicit login name')
        if type(administrator) is not bool:
            raise ValueError("Invalid new user role")
        if (not isinstance(password, str) or not 1 <= len(password.encode('utf-8')) <= 1024
                or any(c in password for c in '\0\r\n')):
            raise ValueError("A new user requires a nonempty bounded password")
        settings = DesktopSettings()
        with self.store.locked():
            self.backend.accounts.by_uid(caller_uid)
            before = self.store.ownership()
            chosen = AccountProvisioner(self.store, self.backend).choose_name(caption, name, before)
            # A new person is a new root, never a sibling in the caller's family.
            after = Ownership((*before.families, (chosen,)))
            pending = None
            try:
                pending = self.backend.create(chosen, caption, ('sudo',) if administrator else ())
                if self.backend.has_processes(pending.account.uid):
                    raise RuntimeError("The allocated account already has processes")
                self.store.save_settings(chosen, settings)
                self.store.save_workspace_name(chosen, 'Home')
                self.store.save_ownership(after)
                self.backend.activate_user(pending, password)
                return pending.account
            except Exception:
                if pending is None:
                    try:
                        retained = self.backend.accounts.account(chosen, missing_ok=True) is not None
                    except Exception:
                        retained = True
                    raise CreationError(chosen, retained=retained) from None
                try:
                    if not self.backend.can_rollback(pending):
                        raise RuntimeError("New user may already be active")
                    current = self.store.ownership()
                    if current == after:
                        self.store.save_ownership(before)
                    elif current != before:
                        raise RuntimeError("User ownership changed during provisioning")
                    if chosen in self.store.workspace_names():
                        self.store.remove_workspace_name(chosen, expected='Home')
                    if self.store.has_settings(chosen):
                        self.store.remove_new_settings(chosen, settings)
                    self.backend.remove_pending(pending)
                except Exception:
                    raise CreationError(chosen, retained=True) from None
                raise CreationError(chosen, retained=False) from None
