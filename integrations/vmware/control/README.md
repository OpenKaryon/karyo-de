# VMware exchange control

`karyo-vmware` is an explicit administration command for the native Karyo
coordinator. It does not replace vendor
tools, run at boot or change the display manager. Install the independent
`vmware-control-runtime` CMake component as `karyo-vmware-control`.

```sh
karyo-vmware status
sudo karyo-vmware doctor
karyo-vmware restart
karyo-vmware stop
karyo-vmware start
```

Status is read-only and requires no privilege. Doctor reports process identities,
kernel waits/stacks when readable, the verified mount connection and its pending
request count. Both accept `--json`. A running process is not proof of working
end-to-end clipboard payload delivery. No clipboard contents, source file names or application data are inspected.

Start/stop/restart ask for sudo when necessary; no password is supplied through
arguments or saved by the command. Run them as the unlocked active local desktop
user. They refuse a different user's channel or an unrecognised coordinator.
The system/root vmtoolsd and ordinary applications are left running.

Restart saves a root-only diagnostic report, captures the original GUI session,
briefly freezes the captured supervisor, confirms its stopped state and refreshes
the worker inventory before stopping those workers. It aborts only the
verified VMware FUSE connection and lazily detaches that mount. It starts the
vendor vmblock unit and relaunches the coordinator as its actual ordinary user
inside the original native logind scope, mount namespace, network namespace and
filesystem root. A pinned, verified live labwc process anchors this context across
stop/start; environment variables and account names do not choose namespaces.
The privileged mount recovery uses the native systemd mount view, including when
sudo was invoked inside a private graphical mount namespace. No SSH environment
is used to impersonate a graphical session. Signals use pidfds and kernel start identities. A failed
recovery always unfreezes the coordinator; it does not leave SIGSTOP behind.
If a new coordinator exits or cannot start vmusr within the readiness budget,
its captured workers are stopped before reporting failure. A later start can
retry without mistaking that failed attempt for an established coordinator.

**Stop and restart cancel incomplete VMware file transfers.** Recopy the source
after restart. Stop leaves the coordinator stopped, rather than allowing its
watchdog to silently restart workers. Start reuses protected session metadata;
it refuses a different login or boot. If the desktop has changed or no original
coordinator was captured, log into Karyo again instead of guessing its environment.

Root-only reports and coordinator stderr are under `/var/log/karyo-vmware/`.
Transient session metadata is under `/run/karyo-vmware-control/`; it contains
only selected display/bus/session settings, not the whole process environment.
This command intentionally does not watch or automatically abort live transfers:
a pending FUSE request alone can be normal while a copy waits for its payload.

Upstream's [FileBlockMonitorThread](https://github.com/vmware/open-vm-tools/blob/master/open-vm-tools/services/plugins/dndcp/copyPasteUIX11.cpp)
performs a blocking notification read and requests the file transfer only when
another application accesses the staged file. That explains why a waiting
request alone does not establish a deadlock or identify a broken file. The
observed shutdown-time kernel wait still needs its own captured stack/trace;
this source comparison is not proof of this incident's exact request opcode.

This is an explicit recovery facility, not a claimed fix for an upstream
deadlock. It does not infer a broken transfer from a pending-request count.

Build the standalone component without Qt or a complete desktop build:

```sh
cmake -S . -B /tmp/karyo-vmware-control-build -DCMAKE_INSTALL_PREFIX=/usr
ctest --test-dir /tmp/karyo-vmware-control-build --output-on-failure
DESTDIR=/tmp/control-package cmake --install /tmp/karyo-vmware-control-build \
  --component vmware-control-runtime
```

The package requires Python 3.9+, systemd/logind, util-linux, sudo and open-vm-tools.
Management requires a real unified-cgroup Debian/Ubuntu VMware guest and the
existing native Karyo session coordinator and labwc compositor. Other user, PID,
IPC, UTS or cgroup namespace layouts are rejected rather than approximated. No setuid binary, sudoers exception
or stored password is installed. Add this package to image inputs when the
corresponding Builder cohort is produced; do not silently change existing pins.
The colocated `builder.recipe.json` uses the ordinary package stage against the
DE source root; source changes must be committed before Builder captures them.
