# Unchanged services in workspace contexts

An administrator can install a fixed declaration below
`/usr/share/karyo/workspace-services/<reverse-DNS-ID>.json`:

```json
{
  "schema": 1,
  "id": "org.example.Vpn",
  "executable": "/usr/bin/example-daemon",
  "arguments": ["--config={state}/config.json", "--socket={socket}"],
  "socket": "daemon.sock",
  "workstation_only": false
}
```

This integration keeps the daemon and GUI's native IPC. It does not require the
upstream application to implement the DE's optional desktop-worker bootstrap
protocol. The declaration supplies a fixed executable and argv; substitutions
are limited to captured state, runtime and socket paths plus the workspace operator GID. No shell is evaluated.
Only administrator-owned installed declarations are accepted. Product-specific
arguments, package choices and server configuration belong to the distribution
configuration; the generic DE does not select them.

`karyo-workspace-service org.example.Vpn` activates the service for the current
actual login and prints the verified native socket endpoint. A distribution's
launcher can pass that endpoint to an unchanged GUI or CLI through the upstream
application's ordinary flags. The GUI retains its own protocol and browser flow.
There is no host-global fallback or caller-selected account/namespace. A service
restricted to the workstation marker cannot be enabled merely by selecting the
Work application catalog.

The existing stock-service journal captures declaration digest, persistent state,
unit invocation, executable, kernel namespace and socket inode. Each workspace
gets its own native daemon, state and resolver/service view. The namespace-local
single-VPN rule remains shared with other stock and registered workers. A second
provider cannot adopt an existing service instance. Lifecycle cleanup stops the
captured daemon before retiring DNS and the namespace. Normal restart restores
only the same declared service; stale or changed receipts are retained.

The built-in stock service keeps its existing protocol and receipts. Other
unchanged Unix-socket services use this declaration mechanism. Installed data and
normal command-line compatibility still require native acceptance for the chosen
upstream package; a declaration alone is not proof of working authentication,
payload routing or GUI behavior. Root-managed service state outside a user's
home is not covered by home-directory encryption.

The native fixture `profiles/tests/native_registered_service.py` runs on a
separate disposable Debian or Ubuntu QA guest. It checks two actual namespace
identities, private DNS plus TCP/UDP before and after independent service
restart, persistent per-context state, fresh journal restore, owned cleanup and
an unchanged host network snapshot. This is a generic Unix service lifecycle
check; upstream VPN enrollment and payload acceptance remain separate gates.

A daemon that uses a fixed native state location despite a config-file flag can
specify optional `state_directory: "/var/lib/example-service"`. The service view
binds only that workspace's captured private data directory there. The target
must be one fixed `/var/lib` child; owner and package-manager state cannot be
shadowed. The daemon's actual mount identity is checked before publication.
