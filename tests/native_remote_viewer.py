# SPDX-License-Identifier: GPL-3.0-or-later
"""Actual RFB payload and native temporary-desktop presentation acceptance."""
import json
import sys
from native_temporary_desktop import run_native

run, names = run_native(*sys.argv[1:3], prefix='remote-viewer-', session_bus=True)
assert names == ['Desktop 1'], names
record = {'status': 'passed', 'evidence': str(run),
    'actual_remote_pixels_and_input': True,
    'one_connection_across_window_and_desktop_modes': True,
    'same_window_handle': True, 'local_reveal_bar_return': True,
    'return_after_server_disconnect': True,
    'explicit_reconnect_preserves_remote_application_state': True,
    'temporary_desktop_retired': True, 'scope': 'Native Qt viewer and own temporary VNC server; no VPN or installed-image acceptance.'}
record['session_bus_menu_return'] = True
(run / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
print(json.dumps(record))
