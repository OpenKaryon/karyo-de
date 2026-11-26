# SPDX-License-Identifier: GPL-3.0-or-later
"""A slow successful startup must not inherit a kernel-command deadline."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from karyo_profiles.networks import NetworkCommand
from karyo_profiles.runtime_policy import _ActivationCommand


class RuntimeActivationTest(unittest.TestCase):
    def test_slow_success_is_allowed_only_for_activation(self):
        command = (sys.executable, "-c", "import time; time.sleep(11); print('ready')")
        with self.assertRaises(TimeoutError):
            NetworkCommand().run(*command)
        self.assertEqual(_ActivationCommand().run(*command), "ready\n")


if __name__ == "__main__":
    unittest.main()
