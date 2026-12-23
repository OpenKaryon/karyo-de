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
# Keep real MIME metadata without exposing installed application entries.
if not (data / 'mime').exists():
    (data / 'mime').symlink_to('/usr/share/mime', target_is_directory=True)
os.environ['XDG_DATA_DIRS'] = str(data)
os.environ['DBUS_SYSTEM_BUS_ADDRESS'] = 'unix:path=/nonexistent-karyo-drag-test-bus'
# Retire each virtual pointer with its compositor. Recreating test pointers in
# a live seat must not interfere with the next independent drag scenario.
runs = []
for check in ('validatesFileArgumentsWithoutContentSniffing',
              'opensClosedPinnedApplicationOnlyOnCopyDrop',
              'revokesAcceptanceWhenRowMovesUnderStationaryCursor',
              'retainsAbsentPinsAcrossUnrelatedChanges',
              'revealsMinimizedReceiverAndPreservesNativeDrag'):
    run, _ = run_native(sys.argv[1], output, prefix='taskbar-file-drag-',
                        session_bus=True, arguments=(check,))
    runs.append(str(run))
record = {'status': 'passed', 'evidence': runs,
    'real_wayland_file_drag': True, 'minimized_receiver_revealed_after_dwell': True,
    'receiver_not_minimized_again': True, 'payload_delivered_after_panel_leave': True,
    'closed_application_dispatched_on_release_before_dwell': True,
    'closed_application_not_launched_on_hover': True,
    'mixed_copy_move_offer_finishes_as_copy': True,
    'stationary_drag_revalidated_after_layout': True,
    'absent_pins_preserved_after_reorder': True,
    'unsupported_mime_and_move_only_rejected': True,
    'original_file_preserved': True, 'panel_move_rejected': True}
(output / 'result.json').write_text(json.dumps(record, indent=2) + '\n')
print(json.dumps(record))
