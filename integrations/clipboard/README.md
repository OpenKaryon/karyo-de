# Optional X11 / Wayland clipboard transport

This ordinary-user adapter preserves UTF-8 text, PNG and lazy local file URLs
between one Wayland compositor and an X11 server. It adapts the prototype
VMware clipboard owner/bridge from donor revision
26bad17cef413d26c36c117f2f1123dca4edded7. Own code is GPL-3.0-or-later; x11rb,
rustix, X11, XFixes, wl-clipboard, xclip and the python-xlib of the tests retain
their upstream licenses.

The Python bridge watches both clipboards. A native Rust program, the
[X11 owner](rust/owner/README.md), serves every value that the bridge copies to
X11 and tells it the age of PRIMARY. The bridge only runs the owner that is
installed beside its Python package. With the prefix `/usr` this is
`/usr/libexec/karyo/clipboard/karyo-xclipboard-owner`. No option or variable
selects another one and nothing replaces it: without the owner the bridge ends
with an error.

## Build and install

The build needs Cargo and the crates of the distribution, but no network.
`CARGO_HOME` names the configuration that the [owner](rust/owner/README.md)
describes. The source tree can be read-only.

```sh
cmake -S integrations/clipboard -B build -DCMAKE_INSTALL_PREFIX=/usr
cmake --build build
cmake --install build --component xclipboard-runtime
```

The complete desktop includes the same `cmake/XClipboard.cmake` and has the same
requirements. The component contains a program for one architecture, and its
package needs a matching architecture field. It runs with Python 3, libX11,
libXfixes, wl-clipboard and xclip, and no longer needs python3-xlib. Without a
package manager, delete the unused `karyo_xclipboard/owner.py` of older versions.

It installs no service/autostart or VMware daemon, changes no system
configuration and does not claim the host clipboard by itself. An ordinary
graphical session may explicitly run karyo-xclipboard with both DISPLAY and
WAYLAND_DISPLAY set. Stop it before another adapter owns that pair.

## Behavior

The X11 owner provides TARGETS, TIMESTAMP, MULTIPLE and bounded incremental
transfers, leaving PRIMARY unchanged. Local file lists are copied as URLs,
without opening VMware vmblock staging paths. File-copy semantics are preserved;
cut is deliberately normalized to copy. Supported limits are 1 MiB for text/file
URLs and 32 MiB for PNG. Clipboard bytes are not written to disk or logged.

The owner limits INCR streams to 32 and reads MULTIPLE metadata with a fixed
bound; the bridge retains at most 4 owner processes. SIGTERM/SIGHUP/SIGINT run
owned-process cleanup, X11 connections close and notifier drains have time/byte
bounds. Sensitive password-manager hints are neither exported nor replaced by
an incoming X11 value. These are metadata hints, not secret-content detection.

This is one protocol component of VMware integration. Active-seat vmusr handover,
actual VMware host exchange, drag/drop, shared folders and display following
remain separate integration work. Family sharing is a different opt-in package.

Protocol reference: [ICCCM selections](https://www.x.org/releases/X11R7.7/doc/xorg-docs/icccm/icccm.html).
No upstream text/code from that specification is embedded here.

## Tests

```sh
ctest --test-dir build -R xclipboard --output-on-failure
```

`xclipboard-rust` runs the tests of the crate and needs no X server.
`xclipboard-protocol` runs the files in `tests` against the bridge and the built
owner in a private installation below the build directory. It needs an ordinary
account, Xvfb, xclip and python3-xlib, and labwc and wl-clipboard for the
complete bridge. A case without its programs is skipped and says why.

Without a build, the tests of the bridge still run from the source tree. Only
those of the native owner are skipped:

```sh
python3 -B -m unittest discover -s integrations/clipboard/tests -v
```

`KARYO_XCLIPBOARD_TEST_MODULES` names the `karyo/clipboard` directory of another
installation. Only the tests read it, and then a missing owner is an error.

The Xvfb owner tests cover MULTIPLE, repeated multi-megabyte INCR, bounded
simultaneous requests and oversized-property refusal. A real isolated headless
labwc plus independent Xvfb pair verifies identical-image recopy after PRIMARY
changes, PNG and lazy file URLs in both directions, and local sensitive
preservation during a remote copy. The client that owns PRIMARY for them is
`tests/primary_fixture.py`. This does not use the VMware host clipboard.

The fixed-host tests/installed-acceptance.py gate runs all 24 cases against the
installed modules and owner on the disposable native guests, with capabilities
dropped and NoNewPrivileges for the ordinary QA account. It expects
`primary_fixture.py`, `test_bridge.py` and `test_owner.py` in
`/usr/local/libexec/karyo-qa-xclipboard-tests`. It checks
privileged/missing-display invocation refusal, unchanged original Home,
account/PAM/display-manager hashes and clean package verification. Captured
QA test files are removed; root 0600 receipts retain only test outcomes/metadata.
These tests use their own Xvfb/headless compositor, leaving the original Home
display and VMware host clipboard untouched.

## Recorded results

The former Python owner passed the source suite and the installed gate, 21 cases
each, on Debian 13 and Ubuntu 26.04. These records do not cover the native owner,
which has to pass both again. Source protocol acceptance is not evidence that
VMware's host channel or installed native guest integration has passed. See
Builder's validation records for actual results.
