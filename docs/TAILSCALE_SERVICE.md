# Stock VPN service contexts

Status: stock Tailscale startup, ordinary CLI selection and no-login lifecycle
are accepted on Debian 13 and Ubuntu 26.04.1. Tailnet admission and encrypted
VPN traffic are separate, explicitly deferred gates.

## Optional installation and use

The DE supports an independently installed, unchanged `/usr/bin/tailscale` and
`/usr/sbin/tailscaled`. It neither forks the client nor implements its LocalAPI.
Installing DE packages starts no VPN or shared host daemon. Before using managed
instances, the administrator must disable the upstream package's shared system
unit. Existing host node credentials are not automatically migrated.

Inside an isolated workspace, use `karyo-network-tailscale status`, `set`, `up`
or `down`. The managed client PATH also contains a `tailscale` alias. Version
and help need no daemon; other commands acquire that workspace's instance using
the fixed polkit helper and then execute the unchanged CLI with its private
socket. Do not use sudo for these ordinary commands. The standard operator
preference grants that workspace account its own LocalAPI access.

The routing hint is not authority: the root owner derives the actual active,
unlocked login from the native helper peer, pins its network and resolver, and
selects a captured workspace. No UID, PID, path or namespace comes from the
request. The ordinary client separately verifies the root socket publication
and peer. A failed operation never falls back to the shared host socket; socket
overrides are rejected. This is a fixed stock-service action, not an arbitrary
privileged program-launch API.

Each instance retains its standard daemon and CLI protocols, but has separate
state, lock, runtime socket, network stack and resolver/system-bus view. Only
NET_ADMIN and NET_RAW enter the daemon's capability set. Initial launch rejects
an already present extra virtual interface: one active VPN per workspace is the
supported configuration. Simultaneous VPNs inside one workspace are not an
accepted combination.

## Durable lifetime

Journal schema 22 extends the existing private network-service receipt with an
optional typed stock collection. State creation, worker launch, operator setup
and retirement have acknowledged phases. Restoration checks the recorded
account/home generation, unit invocation, PID/start, executable, runtime/socket
identities, private mounts and namespace. An unacknowledged or changed worker
is retained for review; a path name alone cannot authorize adoption.

The stock unit and descendants participate in the namespace consumer inventory.
A captured stopped worker can reopen in the same context; ordinary observation
uses the existing bounded monitor and retry interval. Discovery of retained
state cannot escape that per-workspace handler. Stock services stop before the
base network manager, resolver and namespace during whole-workspace teardown.
Persistent state remains private to the same account generation. `tailscale
down` uses the ordinary upstream operation; the daemon itself lives until
workspace teardown, so a CLI exit does not terminate it.

New user-manager and child-session views hide conventional shared host socket
and state paths. Their explicit `stock_clients` receipt flag preserves exact
reconstruction of older policies. Existing live sessions must sign out and back
in after upgrading; the new helper refuses an old client view. The supported
entry points select the private socket explicitly, including the main PAM
session's applications launched by `karyo-launch`. Explicit administrator access
to host services is outside this ordinary-client routing contract.

## Native observations and limits

Official unmodified Linux amd64 Tailscale 1.104.7 binaries agree with the
upstream archive SHA256. Two simultaneous no-login instances reach `NeedsLogin`
with distinct namespaces, resolvers, sockets, invocations and state directories.
Ordinary UID clients change their own hostname through standard LocalAPI. Direct
DNS/TCP/UDP payloads retain separate views before and after daemon startup.
Journal restoration, stop/restart, captured daemon crash/reopen and whole-scope
cleanup preserve the neighbor's captured objects and working direct payloads.
All fixture accounts and owned resources retire; the host baseline is restored.

A separate real-PAM fixture tests the normal application scope, production
stock-service dispatcher, self-authentication through polkit, CLI selection,
controller journal reopen and session-exit cleanup. It is not a graphical login
test. Ubuntu's polkit 127 built-in terminal-agent failure is tracked in
[upstream issue 686](https://github.com/polkit-org/polkit/issues/686); a separate
ordinary `pkttyagent` exercises the same authorization without changing the
system helper or policy. The desktop supplies its own authentication agent.

Entries: `profiles/tests/native_stock_lifecycle.py`, the `--stock-service` mode
of `native_pam_entry.py`, and the ordinary `native_stock_auth.py` helper. Older
`native_tailscale.py` retains the smaller primitive-only observation. These
entries are restricted to explicit disposable QA hosts, not user installations.

These are direct payloads outside a VPN, not authenticated tailnet routing,
tailnet DNS, selected exit-node traffic or connected-tunnel crash recovery.
No account or auth key was used. No new ISO, archive publication or installed
user-machine acceptance is implied by these local package and native gates.
