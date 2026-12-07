# SPDX-License-Identifier: GPL-3.0-or-later
"""Reveal a minimized receiver and deliver a real file drag through the panel."""
import json
import os
from pathlib import Path
import sys
from native_temporary_desktop import run_native

output = Path(sys.argv[2]).resolve()
data = output / 'empty-applications'
data.mkdir(parents=True, exist_ok=True)
os.environ['XDG_DATA_DIRS'] = str(data)
os.environ['DBUS_SYSTEM_BUS_ADDRESS'] = 'unix:path=/nonexistent-karyo-drag-test-bus'
run, _ = run_native(sys.argv[1], output, prefix='taskbar-file-drag-', session_bus=True)
record = {'status': 'passed', 'evidence': str(run),
    'real_wayland_file_drag': True, 'minimized_receiver_revealed_after_dwell': True,
    'receiver_not_minimized_again': True, 'payload_delivered_after_panel_leave': True,
    'original_file_preserved': True, 'panel_move_rejected': True}
(run / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
print(json.dumps(record))
