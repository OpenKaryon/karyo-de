# Terminal input

In the terminal text area, right click copies the current selection. With no
selection it pastes the clipboard instead. Shift+right click opens the context
menu with Copy, Paste, Find, Clear and New tab. Existing copy-on-selection and
Ctrl+Shift+C / Ctrl+Shift+V remain available. Ctrl+click opens HTTP/HTTPS links.

Copying selected output never sends clipboard contents to the terminal process.
Pasting uses the existing terminal widget's paste handling, including bracketed
paste when enabled by the running application. Explicit program execution,
shell startup and terminal mouse-reporting behavior are unchanged.

The input regression uses an actual terminal process: it selects output,
right-clicks to copy with different text in the clipboard, then clears the
selection and pastes a token which the child process records. It also checks the
Shift+right-click menu and the existing Ctrl+click link behavior.
