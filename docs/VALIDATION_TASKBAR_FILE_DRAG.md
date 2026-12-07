# Taskbar file-drag validation

## Open files through application icons

A local file dropped on a pinned or running application icon is dispatched
through that application's desktop entry. The entry must declare the file's
MIME type (including MIME inheritance), an explicit `%f`, `%F`, `%u` or `%U`
argument, and an available executable. Unsupported entries, remote URLs and
Move-only offers are rejected. Hover does not launch a closed application;
eligible drops do not wait for the running-window dwell timer.

Files receive absolute paths for `%f`/`%F` and encoded file URLs for `%u`/`%U`.
Single-file codes dispatch each file separately; list codes dispatch once.
File contents are not read during hover. Opening never moves or deletes the
original. Dispatch failures produce a non-blocking error dialog. A successful
dispatch confirms process start, not an application's asynchronous parsing.

The production panel was built with Debian 13 / Qt 6.8.2. An ordinary-user
fixture in its own headless labwc 0.8.3 uses the existing real virtual-pointer
client, independent source processes and a desktop-entry receiver. It passed:

- Release on a closed pinned icon after 120ms, with no launch during hover.
- Copy-only and mixed Copy/Move sources; both return CopyAction on success.
- A Move-preferred mixed source still completes as CopyAction.
- Unsupported MIME and Move-only sources return IgnoreAction without dispatch.
- The receiver gets the exact encoded file URL; the original is unchanged.
- Paths with spaces, missing files/executables and unsupported Exec declarations.

During the drag, the destination tile has an accent fill, outline and small
plus badge when it accepts the file. A rejected destination has a red outline
and no-entry badge, so refusal is visible independently of the source's cursor
theme. Leaving the tile, dropping, hiding or disabling the target clears this
feedback; the ordinary focused-window background remains independent.

The native fixture also checks the actual source's override cursor: DragCopy
for accepted Copy and mixed offers, Forbidden for unsupported MIME and Move-only
offers. It captures the production tile's accepted/rejected rendering and checks
that moving away/back and releasing clear or restore the expected feedback.
The virtual-pointer reply reader waits for a complete line, including when a
pipe splits the acknowledgement from its newline.

Qt Wayland's normal accepted response advertises all source actions, while an
external drop is finished even when the widget rejects Drop. The panel leaves
Qt's drag response rejected, then publishes a native COPY-only offer for an
eligible destination. Generation and offer-identity checks cancel queued work
on motion, leave, drop or output retirement. Qt private headers already used
by the panel provide the current offer. Its hidden trivial accessor is supplied
locally with identical semantics; Qt itself is neither replaced nor modified.
The adapter also passed a compile check with Ubuntu 26.04 / Qt 6.10.2. That
compile check is not a second native compositor acceptance run.

## Reveal running windows

Pause over a running application's icon for 600ms to reveal its most recent
window, then continue the native drag into that window to attach or open the
file there. Staying on the icon does not minimize it, cycle windows or start
another instance. This remains available for applications without an Open With
declaration, whose icon rejects a direct drop.

The Debian native fixture passed the complete source → panel hover → minimized
receiver → window drop sequence with exact payload delivery. A Move-only drop
released on the panel is rejected and preserves the source. Keyboard focus may
remain with the source during a drag; visibility and payload delivery establish
the reveal. Each pointer scenario owns a separate compositor lifetime.

Focused native-window button tests previously passed on Debian / Qt 6.8.2 and
Ubuntu / Qt 6.10.2: Copy/Move/Link offers, dwell across motion, one activation
per hover and leave/hide/disable/last-window cancellation.
