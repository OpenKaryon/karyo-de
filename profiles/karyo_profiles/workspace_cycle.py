# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose an own-family target; the existing switch helper reauthorizes it."""
import json
import os
import subprocess
import sys
from .model import account_name


def target(rows, direction):
    if direction not in ('next', 'previous') or not isinstance(rows, list) or not 1 <= len(rows) <= 1024:
        raise ValueError('Invalid workspace list')
    names, current = [], []
    for row in rows:
        if not isinstance(row, dict) or type(row.get('current')) is not bool:
            raise ValueError('Invalid workspace entry')
        name = account_name(row.get('user'))
        if name in names:
            raise ValueError('Duplicate workspace entry')
        if row['current']:
            current.append(len(names))
        names.append(name)
    if len(current) != 1:
        raise ValueError('The current workspace is ambiguous')
    step = 1 if direction == 'next' else -1
    index = (current[0] + step) % len(names)
    return None if index == current[0] else names[index]


def main(directory):
    if sys.argv[1:] not in (['next'], ['previous']):
        return 2
    try:
        result = subprocess.run(['/usr/bin/pkexec', directory+'/desktop-list'],
            capture_output=True, timeout=10, check=True)
        if len(result.stdout) > 256 * 1024:
            raise ValueError('Workspace response exceeds its limit')
        chosen = target(json.loads(result.stdout), sys.argv[1])
        if chosen is not None:
            command = ['/usr/bin/pkexec', directory+'/desktop-switch', chosen]
            os.execv(command[0], command)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        print('Could not switch the current user workspace', file=sys.stderr)
        return 1
