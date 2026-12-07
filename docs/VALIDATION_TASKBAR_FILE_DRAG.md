# Taskbar file-drag validation — 2026-12-07

The production taskbar and button code was built with Debian 13 / Qt 6.8.2.
The native fixture runs ordinary processes in its own headless labwc 0.8.3
and session bus, with private configuration and a generated text file. It
uses the existing virtual-pointer fixture rather than synthetic widget events
for the end-to-end sequence.

The native run passed: start a file drag in one application, pause over the
minimized receiver's taskbar icon, reveal that receiver, continue into its
window, and deliver the exact payload. Staying on the icon does not minimize
the receiver again. A second drag offers Move and releases on the panel;
the source receives IgnoreAction, the receiver receives nothing, and the
original file remains unchanged. No application-specific API is used.

Keyboard focus may remain with the source during a native drag. Visibility
and actual payload delivery establish the reveal, rather than requiring an
activated-window flag that a compositor may defer until the drag ends.

Focused native-window event tests passed on Debian 13 / Qt 6.8.2 and Ubuntu
26.04 / Qt 6.10.2. They cover Copy/Move/Link offers, dwell across motion,
one activation per hover, leave/hide/disable/last-window cancellation and
text/closed-application rejection. Ubuntu evidence here is the button test,
not a second native compositor acceptance run.

The panel observes native-window events and rejects the offer. Accepting a
widget drag with IgnoreAction is insufficient on Qt Wayland 6.8: its platform
response can still advertise the source's supported actions. The real Move
rejection is therefore an essential regression gate alongside successful
payload delivery to a different application window.
