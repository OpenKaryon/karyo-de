# SPDX-License-Identifier: GPL-3.0-or-later
"""Framing and fixed socket of the family clipboard, as its client uses them.

The other side is the Rust broker in profiles/rust/clipboard.
"""
import hashlib
import os
from pathlib import Path
import stat
import struct

from .storage import trusted_directory

SOCKET = '/run/karyo/clipboard.sock'
LIMIT = 8 * 1024 * 1024
FRAME_LIMIT = LIMIT + 128
ZERO = bytes(32)
TYPES = (b'text/plain;charset=utf-8', b'image/png')


def read_exact(connection, size):
    result = bytearray()
    while len(result) < size:
        block = connection.recv(min(65536, size-len(result)))
        if not block:
            raise ValueError('Incomplete clipboard frame')
        result.extend(block)
    return bytes(result)


def receive(connection):
    size = struct.unpack('!I', read_exact(connection, 4))[0]
    if not 34 <= size <= FRAME_LIMIT:
        raise ValueError('Unsupported clipboard frame size')
    return read_exact(connection, size)


def send(connection, data):
    if not 34 <= len(data) <= FRAME_LIMIT:
        raise ValueError('Unsupported clipboard response size')
    connection.sendall(struct.pack('!I', len(data)))
    connection.sendall(data)


def payload(value):
    mime, separator, data = value.partition(b'\0')
    if not separator or mime not in TYPES or len(data) > LIMIT:
        raise ValueError('Unsupported clipboard content')
    return value


def request(operation, known=ZERO, value=b''):
    if not isinstance(operation, int) or operation not in b'GUSC' or len(known) != 32:
        raise ValueError('Unsupported clipboard operation')
    if operation in b'US':
        payload(value)
    elif value:
        raise ValueError('Unexpected clipboard content')
    return b'\1' + bytes([operation]) + known + value


def parse_response(data):
    if len(data) < 34 or data[:1] != b'\1' or data[1] not in b'DCNEZ':
        raise ValueError('Unsupported clipboard response')
    kind, revision, value = data[1:2], data[2:34], data[34:]
    if kind == b'D':
        payload(value)
        if revision != hashlib.sha256(b'D'+value).digest():
            raise ValueError('Clipboard content checksum mismatch')
    elif value:
        raise ValueError('Unexpected clipboard response data')
    if kind in (b'E', b'Z') and revision != ZERO:
        raise ValueError('Unexpected clipboard response revision')
    if kind == b'C' and revision != hashlib.sha256(b'C').digest():
        raise ValueError('Clipboard clear checksum mismatch')
    return kind, revision, value


def socket_path():
    directory = trusted_directory(Path(SOCKET).parent)
    try:
        info = os.stat(Path(SOCKET).name, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o666:
            raise PermissionError('Family clipboard socket is unavailable or changed')
    finally:
        os.close(directory)
