# VMware control validation — 2026-12-07

The adapted component was tested in a fresh disposable Debian 13 VMware guest,
separate from the existing interactive test VM. The native Wayland session used
private mount and network namespaces; its compositor was the stable context
anchor. No user applications or desktop services were replaced for recovery.

## Native lifecycle

- Root administration: restart, stop and start returned zero. Stop left no live
  captured coordinator, vmusr or worker wrapper. Start recreated one coordinator
  and one vmusr.
- The ordinary-user sudo path was also run inside the actual graphical mount
  and network namespaces. This exposed and then verified the correction for
  recovering vmblock in systemd's mount view rather than only the private view.
- Relaunched coordinator and vmusr retained the original ordinary UID/GID,
  native session cgroup, mount and network namespace identities, and zero
  effective capabilities. The original compositor and root vmtoolsd lifetimes
  were unchanged.
- The recovered vmblock filesystem was present and readable in the restored
  coordinator's mount view. No failed systemd units remained.
- A bounded missing-executable scenario temporarily made vmtoolsd unavailable
  only in this disposable guest. Start failed after its readiness budget and
  left no live captured coordinator or workers. The executable was restored
  in a finally block; subsequent start and stop/start succeeded.

## Focused tests and packaging

Fourteen focused Linux unit cases cover mount selection, native pidfd signals,
scoped worker selection, pause-before-inventory ordering, late worker discovery,
unfreeze on failure, protected metadata and stale-login rejection. Debian 13 and
Ubuntu 26.04 unprivileged runs passed thirteen cases and skipped the root-only
metadata fixture. The disposable Debian root CTest run passed all fourteen.

Standalone CMake configure, CTest and component installation passed. The package
recipe explicitly depends on sudo. Native VMware lifecycle acceptance above is
Debian evidence; Ubuntu container tests are not an Ubuntu VMware acceptance.

## Limits

The original sporadic blocked host transfer was not deliberately recreated.
Process readiness and directory access do not establish end-to-end Windows
clipboard or file payload delivery, nor long-running recurrence prevention.
No host clipboard contents or source file names were inspected. No permanent
watchdog, automatic FUSE abort, sudoers exception or stored password was added.
