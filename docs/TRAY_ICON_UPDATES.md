# Tray icon updates

The host displays each application's supplied StatusNotifierItem icon. Complete
IconPixmap replacement and NeedsAttention/AttentionIcon updates work without
application-specific rules. A normal icon may already contain an unread or
mention marker; the host preserves that artwork rather than drawing a second
marker into it.

The host also composes a separately supplied OverlayIconName or OverlayIconPixmap
over the lower-right part of the selected normal/attention icon. Removing the
overlay returns to the original icon. Named icons keep their existing priority,
with pixmaps as fallback. Composition uses the requested paint size and source
icons rather than replacing every icon with one fixed-resolution image.

Both StatusNotifierItem NewIcon/NewAttentionIcon/NewOverlayIcon/NewStatus and
the standard D-Bus PropertiesChanged notification refresh the item. The latter
is scoped to the current item's interface and includes invalidation-only updates.
Icon changes remain on the workspace's own session bus.

The native D-Bus regression covers complete image replacement and restoration,
attention state, a replaced named bitmap at the same path, overlay addition and
removal, and PropertiesChanged-only refresh. Existing tray-menu and launcher
unread-counter tests also pass on Debian and Ubuntu. Before this change, complete
replacement and named bitmaps passed; overlay composition and PropertiesChanged
were the two failing paths.

The test binary has an optional visual fixture:

```sh
karyo-tray-icons-test --preview /external/icons /own/output [--light]
```

Run it in a disposable Wayland session with grim and an output at least 800x390.
The supplied directory contains normal.png, unread.png and mention.png; optional
@2x variants provide the larger representation. Images pass through the real
StatusNotifierItem receiver before the fixture captures the production tray
renderer at its normal size and an enlarged comparison. Artwork is external,
not bundled in the source or packages. This visual fixture simulates icon state
changes; it does not sign in to a messaging service or send user messages.
