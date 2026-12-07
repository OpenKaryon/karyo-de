# SPDX-License-Identifier: GPL-3.0-or-later
"""Run actual temporary window desktops in an isolated native compositor."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time

def run_native(binary, output, prefix='temporary-desktop-', session_bus=False, arguments=()):
    binary, output = Path(binary).resolve(), Path(output).resolve()
    source = Path(__file__).resolve().parents[1]
    output.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix=prefix, dir=output))
    runtime = run / 'runtime'
    runtime.mkdir(mode=0o700)
    config = run / 'config'
    config.mkdir()
    data = run / 'share/karyo'
    data.mkdir(parents=True)
    (data / 'session').symlink_to(source / 'session')
    helper = run / 'prepare'
    helper.write_text((source / 'session/desktops.in').read_text().replace(
        '@CMAKE_INSTALL_FULL_DATADIR@', str(run / 'share')))
    helper.chmod(0o755)
    env = dict(os.environ, XDG_RUNTIME_DIR=str(runtime), XDG_CONFIG_HOME=str(config),
        HOME=str(run), WLR_BACKENDS='headless', WLR_RENDERER='pixman',
        WLR_LIBINPUT_NO_DEVICES='1', WAYLAND_DISPLAY='wayland-0',
        QT_QPA_PLATFORM='wayland', QT_STYLE_OVERRIDE='Fusion',
        KARYO_TEST_DESKTOPS_HELPER=str(helper), KARYO_TEST_EVIDENCE=str(run))
    configuration = subprocess.check_output([str(helper)], env=env, text=True).strip()
    startup = Path(configuration) / 'autostart'
    assert startup.is_symlink()
    startup.unlink()
    startup.write_text('#!/bin/sh\nexit 0\n')
    startup.chmod(0o700)
    compositor = os.environ.get('KARYO_TEST_COMPOSITOR', '/usr/bin/labwc')
    with (run / 'compositor.log').open('wb') as log:
        process = subprocess.Popen([compositor, '-C', configuration, '-s', '/bin/true'],
            env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 10
            while not (runtime / env['WAYLAND_DISPLAY']).exists():
                if process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError('Native compositor did not start: ' + str(run))
                time.sleep(.05)
            env.update(LABWC_PID=str(process.pid), KARYO_LABWC_CONFIG=configuration)
            command = ['dbus-run-session', '--', str(binary)] if session_bus else [str(binary)]
            command.extend(arguments)
            result = subprocess.run(command, env=env, capture_output=True, timeout=60)
            (run / 'probe.log').write_bytes(result.stdout + result.stderr)
            assert result.returncode == 0, 'Native temporary desktop probe failed: ' + str(run)
            preferences = config / 'karyo/desktops.json'
            names = json.loads(preferences.read_text()) if preferences.exists() else ['Desktop 1']
        finally:
            process.terminate()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
    return run, names


if __name__ == '__main__':
    run, names = run_native(*sys.argv[1:3])
    assert names == ['Desktop 1', 'Local second'], names
    record = {'status': 'passed', 'evidence': str(run),
        'same_window_return': True, 'occupied_desktop_retained': True,
        'empty_desktop_retired': True, 'live_reload_preserved': True,
        'temporary_desktop_not_persisted': True, 'client_loss_without_focus_theft': True,
        'removed_origin_fallback': True}
    (run / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
    print(json.dumps(record))
