# SPDX-License-Identifier: GPL-3.0-or-later
"""Linux capabilities required to construct cross-account test fixtures."""
import os
from pathlib import Path
import unittest

CAP_CHOWN = 0
CAP_SETUID = 7


def has_capability(number):
    # The package SDK runs with UID zero and an empty effective set. Let missing
    # or malformed process metadata fail the test instead of masking a regression.
    for field in Path('/proc/self/status').read_text().splitlines():
        if field.startswith('CapEff:'):
            return bool(int(field.split()[1], 16) & (1 << number))
    raise RuntimeError('Missing effective capabilities')


def change_owner(path, uid, gid):
    if not has_capability(CAP_CHOWN):
        raise unittest.SkipTest('the fixture requires CAP_CHOWN')
    os.chown(path, uid, gid)
