# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.credentials import LocalAccount
from karyo_profiles.networks import NetworkSpec
from karyo_profiles.services import OwnedUnit, ServiceError

ACCOUNT = LocalAccount("work", 1002, 1002, "/home/work", "/bin/bash")


def files():
    value = Mock()
    value.accounts.by_uid.return_value = ACCOUNT
    value.network.spec = NetworkSpec(1002, "ab" * 16)
    value.network.identity = (4, 5)
    value.network.store = SimpleNamespace(_locked=True)
    value.network.path = "/run/netns/" + value.network.spec.name
    value.plan.gid = 1002
    value.plan.bus_address = "unix:path=/run/karyo-resolve-bus-" + "ab" * 16 + "/bus"
    value.plan.runtime_name = "karyo-resolve-" + "ab" * 16
    return value


