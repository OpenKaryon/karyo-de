# SPDX-License-Identifier: GPL-3.0-or-later
"""Remember an unfinished routing edit across network owner lifetimes.

This is a local veto, never an exit assignment. The desktop already enforces
one live network per profile UID. Serialize marker replacement separately so
a late reconciliation cannot unlink a successor's record.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import json
import os
import re
from uuid import uuid4

from .model import root_file
from .storage import atomic_write, trusted_directory


@dataclass(frozen=True, eq=False)
class ExitEdit:
    operation: str
    holder: str


class ExitEdits:
    def __init__(self, store, uid):
        if type(uid) is not int or not 1000 <= uid < 17384:
            raise ValueError('Expected a workspace network UID')
        # Keep directory locks independent for concurrent desktop owners.
        self.directory = store.configuration / 'chain-edits.d' / str(uid)
        self.uid = uid
        self.name = 'pending.json'

    @contextmanager
    def _locked(self):
        fd = trusted_directory(self.directory, create=True)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield fd
        finally:
            os.close(fd)

    def _encode(self, policy, edit):
        # The user can change the loss preference while an edit is pending.
        row = dict(schema=1, uid=self.uid, outer=policy.outer, inner=policy.inner,
                   group=policy.exit_group, operation=edit.operation, holder=edit.holder)
        return (json.dumps(row, sort_keys=True, separators=(',', ':')) + '\n').encode('ascii')

    def require_clear(self):
        with self._locked() as fd:
            try:
                os.stat(self.name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return
            raise ValueError('Unreconciled exit edit for this workspace')

    def claim(self, policy, *, recover):
        with self._locked() as fd:
            try:
                data = root_file(self.name, dir_fd=fd, private=True)
            except FileNotFoundError:
                if recover:
                    raise ValueError('No exit edit to recover') from None
                operation = uuid4().hex
            else:
                if not recover:
                    raise ValueError('An exit edit is already pending')
                row = json.loads(data)
                if (type(row) is not dict or any(type(row.get(key)) is not str
                        or not re.fullmatch('[a-f0-9]{32}', row[key]) for key in ('operation', 'holder'))):
                    raise ValueError('Invalid exit edit record')
                operation = row['operation']
                if self._encode(policy, ExitEdit(operation, row['holder'])) != data.encode():
                    raise ValueError('Exit edit does not match the workspace policy')
            edit = ExitEdit(operation, uuid4().hex)
            atomic_write(fd, self.name, self._encode(policy, edit), mode=0o600)
            return edit

    def finish(self, policy, edit):
        with self._locked() as fd:
            current = root_file(self.name, dir_fd=fd, private=True)
            if self._encode(policy, edit) != current.encode():
                raise ValueError('The exit edit belongs to another lifetime')
            os.unlink(self.name, dir_fd=fd)
            os.fsync(fd)
