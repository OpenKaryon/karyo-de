# Desktop profiles

The public profile runtime gives each desktop an account, home directory,
captured network namespace and private DNS/service view. Home uses the same
isolation mechanism as child desktops. The host owns the physical connection;
each desktop owns its routes, resolver and supported network services.

Installing account helpers alone does not create users, enable private login,
replace PAM or switch the display manager. Distribution policy explicitly enables
the runtime and provisions an initial family through the DE account provisioner.
Package installation is system-wide: different menus and application settings
do not create independent package databases or restrict every executable.

## Build

This directory is part of the complete desktop and also a standalone CMake project
without Qt. Two of its programs are written in Rust: the
[family clipboard broker](rust/clipboard/README.md) and
[karyo-workspace-context](rust/context/README.md), which shows a shell or session
its owner and workspace. The [main README](../README.md) lists the packages that
they need and the configuration in `CARGO_HOME`. Building them writes nothing to
the source tree:

```sh
cmake -S profiles -B build -G Ninja -DCMAKE_INSTALL_PREFIX=/usr
cmake --build build
ctest --test-dir build --output-on-failure
```

## Configuration and password protection

The trusted /etc/karyo/desktops.conf identifies account families, with the main
account first on each line. Configuration is root-owned literal data; it is never
sourced as shell code. Per-account files under /etc/karyo/desktops.d support:

```ini
PASSWORD=none
VPN=none
WORKSTATION=no
```

PASSWORD accepts none, home or separate. Protected entry is authenticated each
time; separate uses the desktop account's own password. WORKSTATION marks role
policy. VPN defaults to none. The experimental chain setting requires an
administrator-provisioned child inventory and both registered packages.
A child provisioned for both loss modes offers a selector under Settings →
Accounts → Workspaces. The corresponding command is `karyo-desktops
chain-loss block` or `karyo-desktops chain-loss direct-inner-only`. The
choice takes effect at the next full login. Keeping the current session
alive leaves its network policy unchanged.
Run `karyo-desktops chain-start` from the active child to start its declared
client. The command confirms launch only. Applications remain offline until
the controller can prove the selected exit. See ../docs/VPN_CHAIN.md for
the outstanding integration requirements. Unknown or duplicate values fail.
Password protection is not home-directory encryption.

## Networks and optional applications

The private NetworkManager view supports stock WireGuard and OpenVPN without
client forks. NetworkManager control and resolved operations must target the
captured desktop context, never a guessed per-user path or the global daemon.
Registered desktop workers provide the generic lifecycle for external software;
see ../docs/DESKTOP_WORKERS.md and ../docs/NETWORK_SERVICE_LIFECYCLE.md.
The worker owner captures actual caller and process identities, private service
views and resource claims before publishing an application endpoint.

Application-specific binaries, adapters, declarations and account configuration
belong in separately maintained overlays. They are not replaced by fictional
executables or commands in the public DE. The example application-role file is
only sample policy and is not enabled by installing the account library.

## Existing systems and migration

Unsupported optional-provider settings and journal receipts require explicit
administrator migration with the original extension. The public runtime refuses
to adopt that state and retains ownership records. It does not sweep unknown
routes, services, DNS objects or namespaces to force startup to succeed. Do not
replace the runtime over an active legacy provider without completing migration.

Normal teardown is journaled and preserves captured ownership. Uncertain cleanup
remains retained for recovery. Installing these source changes on user systems,
new package acceptance and native image acceptance are separate operations.

## Validation

Ordinary profile regression tests live in tests/. Native installed observations
are documented separately from container tests and from physical hardware QA.
docs/ARCHIVED_NETWORK_OBSERVATIONS.md retains anonymized chronological notes;
its placeholders and superseded package names are not installation guidance.

Optional unchanged stock VPN daemons can use the captured service view without
participating in the cooperative worker protocol. See
[stock service contexts](../docs/TAILSCALE_SERVICE.md) for ordinary CLI selection,
the journaled Tailscale lifetime, session-upgrade requirements and the explicit
no-login acceptance boundary.
