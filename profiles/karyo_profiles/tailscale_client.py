# SPDX-License-Identifier: GPL-3.0-or-later
"""Route the unchanged stock CLI to the current workspace's own LocalAPI."""
import json
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import sys

from .network_client import capture, session_context, ENDPOINT, unique
from .storage import trusted_directory

HELPER = '/usr/libexec/karyo/desktop-tailscale-start'


def endpoint(value, hint):
    match = ENDPOINT.fullmatch(hint)
    if (match is None or not isinstance(value, dict)
            or set(value) != {'version', 'socket', 'node', 'pid', 'gid'}
            or type(value['version']) is not int or value['version'] != 1
            or type(value['pid']) is not int or not 1 < value['pid'] < 2**31
            or value['gid'] != os.getgid()
            or not isinstance(value['node'], list) or len(value['node']) != 2
            or any(type(v) is not int or not 0 < v < 2**64 for v in value['node'])):
        raise PermissionError('Invalid stock client activation reply')
    path = Path('/run/karyo-tailscale-' + match[1])/'tailscaled.sock'
    if value['socket'] != str(path):raise PermissionError('The stock endpoint belongs to another workspace')
    directory = trusted_directory(path.parent)
    try:
        info = os.fstat(directory)
        node = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if (info.st_gid != os.getgid() or stat.S_IMODE(info.st_mode) != 0o750
                or not stat.S_ISSOCK(node.st_mode) or node.st_uid != 0 or node.st_nlink != 1
                or [node.st_dev, node.st_ino] != value['node']):
            raise PermissionError('The selected stock socket changed')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC) as connection:
            connection.settimeout(2);connection.connect(str(path))
            peer = struct.unpack('3i', connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if peer != (value['pid'], 0, value['gid']):raise PermissionError('The stock worker lifetime changed')
        after = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if (after.st_dev, after.st_ino) != (node.st_dev, node.st_ino):
            raise PermissionError('The stock socket changed during launch')
    finally:os.close(directory)
    return str(path)


def command(arguments, environment, *, context=session_context, read=capture, run=subprocess.run, select=endpoint):
    if (len(arguments) > 128 or any(not isinstance(arg, str) or len(arg) > 16384
            or any(c in arg for c in '\0\r\n') for arg in arguments)):
        raise ValueError('Invalid stock client arguments')
    if any(arg.startswith('-') and arg.lstrip('-').split('=', 1)[0] == 'socket' for arg in arguments):
        raise ValueError('The workspace selects its own service socket')
    if arguments in (['version'], ['--version'], ['--help'], ['help']):
        return ['/usr/bin/tailscale', *arguments]
    hint = context(environment)
    if not hint:raise PermissionError('Open Tailscale from an isolated workspace')
    read(hint)
    reply = run(['/usr/bin/pkexec', HELPER], capture_output=True, text=True, timeout=45)
    if reply.returncode != 0 or len(reply.stdout) > 4096:
        raise RuntimeError('Could not start this workspace VPN; check authorization or another active VPN')
    value = json.loads(reply.stdout, object_pairs_hook=unique)
    path = select(value, hint)
    read(hint)
    return ['/usr/bin/tailscale', '--socket=' + path, *arguments]


def main():
    try:
        arguments = command(sys.argv[1:], os.environ)
        os.execv(arguments[0], arguments)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        # Never retry against the shared host socket after a failed private call.
        print('karyo-network: ' + str(error), file=sys.stderr)
        return 1
