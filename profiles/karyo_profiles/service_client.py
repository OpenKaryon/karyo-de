# SPDX-License-Identifier: GPL-3.0-or-later
"""Select an owned native socket without replacing an unchanged client's IPC."""
import json
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import sys

from .network_client import capture, session_context, ENDPOINT, unique
from .service_declaration import identifier, load
from .storage import trusted_directory


def endpoint(value, hint, definition):
    match = ENDPOINT.fullmatch(hint)
    if (match is None or not isinstance(value, dict)
            or set(value) != {'version', 'socket', 'node', 'pid', 'gid', 'service'}
            or value['service'] != definition.identifier
            or type(value['version']) is not int or value['version'] != 1
            or type(value['pid']) is not int or not 1 < value['pid'] < 2**31
            or type(value['gid']) is not int or value['gid'] != os.getgid()
            or not isinstance(value['node'], list) or len(value['node']) != 2
            or any(type(v) is not int or not 0 < v < 2**64 for v in value['node'])):
        raise PermissionError('Invalid workspace service activation reply')
    path = Path('/run/karyo-service-' + match[1]) / definition.socket
    if value['socket'] != str(path):
        raise PermissionError('The service endpoint belongs to another workspace')
    parent = trusted_directory(path.parent)
    try:
        info = os.fstat(parent)
        node = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (info.st_gid != os.getgid() or stat.S_IMODE(info.st_mode) != 0o750
                or not stat.S_ISSOCK(node.st_mode) or node.st_uid != 0 or node.st_gid != os.getgid()
                or stat.S_IMODE(node.st_mode) != 0o660 or node.st_nlink != 1
                or [node.st_dev, node.st_ino] != value['node']):
            raise PermissionError('The selected workspace service socket changed')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC) as connection:
            connection.settimeout(2); connection.connect(str(path))
            peer = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if peer != (value['pid'], 0, value['gid']):
                raise PermissionError('The workspace service process changed')
        after = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (after.st_dev, after.st_ino) != (node.st_dev, node.st_ino):
            raise PermissionError('The workspace service socket changed during launch')
    finally:
        os.close(parent)
    return value


def activate(name, *, environment=None, context=session_context, read=capture, run=subprocess.run):
    name = identifier(name)
    environment = os.environ if environment is None else environment
    hint = context(environment)
    if not hint:
        raise PermissionError('Open this service from an isolated workspace')
    read(hint)
    definition = load(name)
    reply = run(['/usr/bin/pkexec', '/usr/libexec/karyo/desktop-service-start', name],
                capture_output=True, text=True, timeout=45)
    if reply.returncode != 0 or len(reply.stdout) > 4096:
        raise RuntimeError('Could not start this workspace service; check its configured scope and active VPN')
    result = endpoint(json.loads(reply.stdout, object_pairs_hook=unique), hint, definition)
    read(hint)
    return result


def main():
    try:
        if len(sys.argv) != 2:
            raise ValueError('Select one installed workspace service identifier')
        print(json.dumps(activate(sys.argv[1])))
        return 0
    except (OSError, ValueError, RuntimeError, PermissionError):
        print('karyo-workspace-service: could not activate the installed service in this workspace', file=sys.stderr)
        return 1
