# Remote Desktop

`karyo-remote` is a Qt viewer using the distribution's maintained LibVNCClient
library (0.9.15 or newer). It does not vendor or fork a VNC implementation.
The viewer runs as the workspace user and uses that workspace's existing
network and DNS. It neither creates a VPN nor changes host routes.

Enter a computer name or IP address, port and the server's credentials.
Credentials stay in the application process; the viewer does not save them in
files or command arguments. Clipboard sharing is optional and disabled by
default. View-only mode suppresses keyboard and pointer input. Authentication,
encodings and TLS negotiation are delegated to LibVNCClient. Transport
protection depends on the server's selected VNC authentication mode; a classic
VNC password by itself does not encrypt screen traffic.

## Local display experiment

On Linux, `karyo-remote --local-display NAME` attaches to an existing RFB
server at `$XDG_RUNTIME_DIR/karyo-remote-NAME/display`. The name accepts
one to 32 ASCII letters, digits, underscores or hyphens. Both directories
must belong to the viewer account and have mode 0700. The viewer checks
the connected peer UID. A failure ends this attempt without a TCP lookup.
Processes running as the same user remain in the same trust boundary.
The caller manages server lifetime and controls the private directory.

This mode starts with clipboard sharing disabled and accepts no credentials.
Window mode, the temporary desktop and cancellation use the regular RFB
session. Closing a viewer does not independently prove a server stopped.

Use `karyo-remote --local-display NAME --separate-desktop` to request a
temporary desktop as soon as the viewer is mapped. The normal window
remains usable on compositors without temporary desktops. The panel can
return the viewer to a window even during the first RFB handshake.

## Presentation and local control

The same native window and RFB connection can move between an ordinary window
and a fullscreen temporary desktop inside the current workspace. The
compositor captures the original ordinary desktop and verifies occupancy before
retiring the temporary desktop. Returning never closes other windows or remote
applications. See [temporary desktop lifetimes](TEMPORARY_DESKTOPS.md).

In fullscreen, move the pointer to the top edge to reveal local controls.
**Return to window** and **Ctrl+Shift+F12** restore the ordinary window.
The local desktop-switching shortcuts remain available; the viewer does not
request keyboard-shortcut inhibition. The Keys menu can explicitly send remote
system key combinations. A dropped connection keeps local controls available
and displays an error with an explicit reconnect action.

The panel's desktop menu also offers **Return … to window** for a live viewer.
Discovery and return are asynchronous on the workspace's private session bus,
with bounded calls. Each instance exports `org.karyo.TemporaryDesktop1` under
its own random service/object name. The panel resolves that name to its unique
bus owner and matches the current stable compositor desktop ID. The viewer
rechecks that ID before requesting return; stale entries cannot act on a later
temporary desktop. This only asks the viewer to move its own window, and does
not provide network, account or foreign-window control.

Connection setup, remote input and frame processing run outside the UI thread.
DNS lookup is asynchronous. Frame publication is coalesced, the input queue is
bounded, and remote displays above 16 million pixels are rejected with an
error. Disconnect interrupts pending protocol reads; window closure waits
asynchronously for the connection worker before exiting. Input is released on
focus loss. The connection socket is not inherited by spawned applications.

## Native acceptance

Enable `KARYO_TEST_TEMPORARY_DESKTOPS` with the matching downstream compositor
and build `karyo-remote-window-test`. The `remote-vnc-session` test uses a real
LibVNCServer fixture for pixels, input, clipboard, authentication failure,
reconnect and cancellation. `remote-vnc-native-window` starts an isolated
headless compositor and tests actual pointer input, unchanged window identity,
one connection through window/desktop transitions, local desktop shortcuts,
the reveal bar, return after server loss, and temporary-desktop cleanup.
It also runs the viewer executable against a private local socket. The
test returns the window through the panel while the server is waiting
and checks that the original socket remains connected.

These source-native checks passed on Debian 13 and Ubuntu 26.04, including
ordinary UID 1000 execution. They do not establish installed-image or VPN
acceptance. Test servers, pointer helpers and screenshots are not installed
with the application.
