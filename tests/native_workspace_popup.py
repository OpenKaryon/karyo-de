# SPDX-License-Identifier: GPL-3.0-or-later
"""Popup geometry and pixels on a private headless Wayland display only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

binary = Path(sys.argv[1]).resolve(strict=True)
output = Path(sys.argv[2]).resolve()
output.mkdir(parents=True, exist_ok=True)
run = Path(tempfile.mkdtemp(prefix='popup-', dir=output))
runtime = run / 'runtime'
runtime.mkdir(mode=0o700)
config = run / 'config'
config.mkdir()
(config / 'autostart').write_text('#!/bin/sh\nexit 0\n')
(config / 'autostart').chmod(0o700)
(config / 'rc.xml').write_text('<labwc_config/>')
env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime), XDG_CONFIG_HOME=str(config),
    HOME=str(run), WAYLAND_DISPLAY='wayland-0', WLR_BACKENDS='headless',
    WLR_RENDERER='pixman', WLR_LIBINPUT_NO_DEVICES='1', QT_QPA_PLATFORM='wayland')
observations = []
with (run / 'compositor.log').open('wb') as log:
    compositor = subprocess.Popen(['labwc', '-C', str(config), '-s', '/bin/true'],
        env=env, stdout=log, stderr=log)
    try:
        deadline = time.monotonic() + 10
        while not (runtime / 'wayland-0').exists():
            if compositor.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError('Private headless compositor failed: ' + str(run))
            time.sleep(.05)
        for row in ('home', 'work'):
            result = subprocess.run([str(binary), str(run / (row + '.png')), row],
                env=dict(env, WAYLAND_DEBUG='client'), text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            (run / (row + '.log')).write_text(result.stderr)
            (run / (row + '.json')).write_text(result.stdout)
            if result.returncode or '.get_popup(' not in result.stderr:
                raise RuntimeError('Native popup regression for ' + row + ': ' + str(run))
            observation = json.loads(result.stdout)
            menu, rename = observation['menu'], observation['rename']
            parent_row, child_row = observation['row'], observation['nestedRow']
            if (observation['parent'] != 'popup-fixture-workspaces'
                    or rename[0] <= menu[0] + menu[2]
                    or rename[1] + child_row[1] != menu[1] + parent_row[1]):
                raise RuntimeError('Misplaced submenu for ' + row + ': ' + str(run))
            subprocess.run([str(binary), str(run / (row + '.png')), row, 'primary'],
                           env=env, check=True, timeout=15)
            observations.append(dict(workspace=row, primaryClick=True, **observation))
    finally:
        compositor.terminate()
        try:
            compositor.wait(timeout=8)
        except subprocess.TimeoutExpired:
            compositor.kill()
            compositor.wait(timeout=3)
receipt = dict(status='passed', observations=observations, evidence=str(run))
(run / 'result.json').write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(receipt))
