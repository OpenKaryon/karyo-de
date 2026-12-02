# Temporary window desktops

Temporary desktops are window groups within the current isolated workspace.
They share its account, home, network and resolver. A viewer can move its own
mapped Wayland toplevel into a temporary desktop and return the same surface
without recreating its application or network connection.

The compositor extension is `karyo-temporary-desktop-v1`. The requesting client
passes its own `wl_surface`; it cannot select a foreign window by a title, PID
or environment variable. Enter captures an existing ordinary origin desktop.
Leave returns the window there, or to an existing ordinary desktop if the
origin was removed. Normal xdg-toplevel fullscreen requests remain separate.
Requests do not change the active desktop while the session is locked.

The compositor checks all remaining views, including minimized and temporarily
unmapped views, before retiring a temporary desktop. Other windows are never
moved or closed by that retirement. An occupied desktop remains available
until those windows leave or close. Losing the controller or its client
releases ownership and eventually retires an empty group without taking focus
away from a different desktop. There is a limit of 32 total desktops.

Stable session IDs are published through ext-workspace-v1. The extension sends
atomic snapshots identifying which entries are temporary. The shell joins
these by ID and excludes temporary entries from persistent desktop names,
including when the two protocol batches arrive in different orders.
Configuration reload updates ordinary desktops and preserves temporary ones.
Sandboxed clients are not offered the privileged control interface.

The internal Qt `TemporaryDesktop` controller provides asynchronous enter and
leave operations, completion/error signals and a bounded response timeout.
The shell and viewer can share `karyo-desktop-spaces` without depending on the
rest of the panel. Full viewer UI, connection handling and panel-menu actions
are separate consumers; this protocol alone does not provide a VNC client.

## Native checks

The compositor recipes contain the matching Debian and Ubuntu patches. Build
the native compositor with the matching downstream wlroots package, then use:

```sh
cmake -S tests/desktop-runtime-consumer -B build-desktop-runtime
cmake --build build-desktop-runtime -j2
KARYO_TEST_COMPOSITOR=/path/to/labwc \
  ctest --test-dir build-desktop-runtime --output-on-failure
```

The fixture starts a separate headless compositor and tests actual window
visibility, unchanged window identity, repeated enter/return, occupancy,
configuration reload, client termination, missing-origin fallback, persistent
names and the existing desktop-switching shortcuts. These checks also run as
ordinary UID 1000 on Debian 13 and Ubuntu 26.04. Source-native acceptance does
not establish packaged viewer, VPN or installed-image acceptance.
