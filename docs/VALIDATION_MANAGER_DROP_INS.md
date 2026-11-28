# Optional manager integration package checkpoint

The optional networkd and LightDM packages contain systemd vendor drop-ins.
Installing a drop-in alone does not make a running system manager reload its
definitions. The original native Debian observation showed NeedDaemonReload=yes,
an empty networkd DropInPaths value and the old unwrapped command even after an
explicit service restart. The existing runtime cooperation validator correctly
refused to enable private desktops; the validator was not weakened.

Version 0.1.3-6 attaches a definition-only daemon-reload hook on configuration
and removal. Both native Debian and Ubuntu package builds completed through
the regular Builder maintainer-script contract. The hook was not executed on
the build host. These are package builds, not a claim of native removal tests.

| Base | Package | Version | DEB SHA256 |
| --- | --- | --- | --- |
| debian | karyo-profile-networkd | 0.1.3-6 | a0bfd5b483567c6604ba11b28773b356cd80ad51e13e3bec4d2e0331a0a12890 |
| debian | karyo-profile-lightdm | 0.1.3-6 | f736173fd7c6112d9cb9332563b64ae9eb9c885ffe4a70108b3bfbcdef4791d3 |
| ubuntu | karyo-profile-networkd | 0.1.3-6 | aa737f0f13806e9ae209de5dafb7c34dd5a7a425ac7917aa6334de4f458e3bac |
| ubuntu | karyo-profile-lightdm | 0.1.3-6 | 692ef3727a751b9aa18888d66ab86303ae4c8e1ac2107c34751f8527565442cd |

## Native Debian installation and upgrade

An ordinary native APT transaction upgraded networkd integration from 0.1.3-5
to 0.1.3-6 and freshly installed LightDM integration 0.1.3-6. Package versions
and installed payload verification passed. Both manager drop-ins appeared in
DropInPaths and NeedDaemonReload became no. The active networkd PID remained
unchanged; LightDM remained inactive. Installing the packages restarted neither
daemon and changed no authentication policy.

A subsequent explicit administrator restart of networkd produced a new PID and
the unchanged runtime startup-marker check passed. Real managed main and child
sessions then started normally for the directory acceptance checkpoint.

## Native Ubuntu installation and live reconfiguration

Fresh installation of both optional integration packages at 0.1.3-6 loaded
their drop-ins with NeedDaemonReload=no. An explicit administrator restart of
the already active networkd then passed the unchanged cooperation validator;
LightDM remained inactive until the ordinary managed Home setup started it.

A later native APT same-version reinstall of exactly those two data packages
ran while Home and two child profiles were live. LightDM, networkd and the
host controller retained their PIDs and invocation identities. All three shell
PIDs, process start times, network/mount namespace identities and directory
configuration hashes remained unchanged. The manager still reported both
drop-ins loaded with no pending reload, and dpkg audit was clean.

This proves native Ubuntu installation and live reconfiguration, not an Ubuntu
upgrade from an older integration version or either base's removal/postrm path.
Those remain separate open observations. Existing VPN and immutable-image
acceptance must not be inferred from these data-package checks.
