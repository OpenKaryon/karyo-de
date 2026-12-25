# SPDX-License-Identifier: GPL-3.0-or-later
"""A model of the family clipboard broker for tests, without sockets or metadata.

It follows the contract in profiles/rust/clipboard/README.md. The test decides
which user belongs to which family.
"""
import hashlib

TEXT = 'text/plain;charset=utf-8\0Hello\nПривет'.encode()
PNG = b'image/png\0' + bytes([137, 80, 78, 71, 13, 10, 26, 10]) + bytes(range(256))
ZERO = bytes(32)
CACHE_FAMILIES, CACHE_LIMIT = 16, 32 * 1024 * 1024


class Model:
    def __init__(self, groups):
        self.groups = groups  # From a user ID to its family. Outsiders are missing.
        self.states = {}  # The least recently used family is first. A cleared one has b''.

    def exchange(self, uid, frame):
        """The reply to a frame without its size, or None if the broker refuses it."""
        operation, known, value = frame[1:2], frame[2:34], frame[34:]
        if len(frame) < 34 or frame[0] != 1 or not self.valid(operation, value):
            return None
        family = self.groups.get(uid)
        if family is None:
            return b'\1E' + ZERO
        state = self.states.pop(family, None)
        if operation == b'U' or operation == b'S' and state is None:
            state = value
        elif operation == b'C':
            state = b''
        if state is None:
            return b'\1Z' + ZERO
        self.states[family] = state
        while len(self.states) > CACHE_FAMILIES or sum(map(len, self.states.values())) > CACHE_LIMIT:
            del self.states[next(iter(self.states))]
        kind = b'D' if state else b'C'
        revision = hashlib.sha256(kind + state).digest()
        return b'\1N' + revision if revision == known else b'\1' + kind + revision + state

    @staticmethod
    def valid(operation, value):
        if operation in (b'G', b'C'):
            return not value
        mime, separator, data = value.partition(b'\0')
        return (operation in (b'U', b'S') and separator != b'' and len(data) <= 8 * 1024 * 1024
                and mime in (b'text/plain;charset=utf-8', b'image/png'))
