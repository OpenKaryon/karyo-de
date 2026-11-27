# Start interaction diagnostics

Three Qt logging categories expose the ordinary Start gesture and application
dispatch boundaries. Debug messages are disabled by default. Set the following
rule in the normal session environment before starting the shell:

```sh
QT_LOGGING_RULES='karyo.shell.start.debug=true;karyo.shell.flyout.debug=true;karyo.desktop.launch.debug=true'
```

The session reads its user-owned `~/.config/karyo/session.env` at entry. A
normal logout/login applies a changed rule. Session stderr is retained in
`~/.local/state/karyo/session.log`. Remove the rule and enter normally again
to return to the default logging level.

`karyo.shell.start` records the pinned press/release cell indices, a drag
transition, activation and the immediate application-dispatch result.
`karyo.shell.flyout` records activation and the existing focus/outside-press
close reasons. `karyo.desktop.launch` distinguishes an unavailable route
launcher, unavailable executable, process-start failure and dispatch-process
completion. A successfully started dispatch process does not alone establish
that the final application opened a usable window.

Messages contain fixed event labels, indices, booleans and process exit/error
codes. They do not record key events, search text, application arguments,
file contents or environment values. Existing dispatch, dismissal and
authorization decisions are preserved. Diagnostics identify the transition
that needs investigation; enabling them does not repair a failed launch.
