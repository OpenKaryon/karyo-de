# Standard user-directory source checkpoint

The session runs the stock updater after initial authentication and before
Files and ordinary clients. Native path selection remains upstream policy;
there are no force/reset flags or English directory names in the launcher.
The corresponding session-entry package requires xdg-user-dirs.

## Source-level session checks

All 17 session-launch contract cases passed on native Debian 13 and Ubuntu
26.04 environments. They include updater-before-client ordering, rejection
before startup authentication, and a usable session after an updater failure
without changing the existing directory configuration.

Tested autostart SHA256: 4d97b14553d95e3e304570e81b25ac22867ac160e4721025ebfde841144da830

Tested session contract source SHA256: 14a9e362f3143742129c65e336324940d04605703afb1d1b77f54297f8477b14

## Real upstream updater checks

| Native base | Updater | Executed as | Result |
| --- | --- | --- | --- |
| Debian 13 | xdg-user-dirs 0.18-2 | ordinary UID 1000 | Passed |
| Ubuntu 26.04 | xdg-user-dirs 0.19-1 | ordinary UID 1000 | Passed |

Both checks execute the actual installed updater and query utility, using real
English and Russian locales. All eight standard directories are created with
the ordinary user's ownership. A second invocation retains configuration bytes.
An existing custom Documents path and its file survive; an explicitly disabled
Pictures directory is not recreated.

The original minimal Ubuntu fixture lacked the Russian translation catalog and
therefore produced the valid English fallback. Its failed localized-name
expectation is retained separately. The native package inventory identifies
the catalog in language-pack-gnome-ru-base; the accepted localized fixture
installs that distribution translation package. No updater or translation is
replaced with a private copy, and this does not require a specific language
pack for users who select another locale.

## Installed Debian session checkpoint

A separate Debian 13 native QA guest installed the four updated session
packages through a signed local APT snapshot: session-entry 0.1.0-2, session
0.1.0-2, profile-session 0.1.3-6 and profile-runtime 0.1.3-7. All exact package
versions were read back and dpkg reported no incomplete transaction. The
original installation observer had an architecture-qualified package-name
comparison error after APT succeeded; its failure was retained and the
installed cohort was verified independently without repeating installation.

Ordinary managed main login created all eight English Home directories.
The normal Start command launcher then ran the desktop-switch frontend inside
its actual application scope. First entry to Work created all eight Russian
directories, including Documents as Документы. A further ordinary switch to
an existing-profile fixture retained its exact directory-configuration bytes,
custom Documents path and file, and explicitly disabled Pictures choice.
Both switch commands exited zero. Home's original configuration hash remained
unchanged while the adjacent desktop sessions were running.

Observed installed autostart SHA256:
4d97b14553d95e3e304570e81b25ac22867ac160e4721025ebfde841144da830

These observations use real packaged session entry, PAM, native user managers
and the compositor. They do not claim acceptance of the account-creation
dialog or a new ISO. Existing accepted image artifacts were not modified.

## Installed Ubuntu session checkpoint

A separate Ubuntu 26.04.1 native QA guest installed the Ubuntu-built UI and
profile cohort through signature-checked APT with its ordinary distribution
dependencies. All 18 selected package versions were verified after the single
transaction, dpkg audit was clean, and a pre-existing test file retained its
device, inode, ownership, mode and content identity. Temporary fixture service
start policy was restored after installation. The local fixture repository's
suite label is a producer limitation, not a public Ubuntu archive claim.

Ordinary LightDM/PAM Home entry created all eight English directories. Native
Start command activation and the normal desktop-switch frontend then entered
Work and an existing-profile fixture. Work created all eight Russian directory
names using the installed distribution catalog. The existing profile retained
its configuration bytes, custom Documents file and disabled Pictures choice.
Home's original configuration remained unchanged while all three desktops lived.
The installed autostart hash matches the Debian checkpoint above.

These are packaged-session observations on both native bases. They do not
claim a new installation image, physical-hardware performance, password-dialog
or account-creation-dialog acceptance. Subsequent temporary diagnostic overlays
on a disposable guest are separate from this stock packaged-session checkpoint.
