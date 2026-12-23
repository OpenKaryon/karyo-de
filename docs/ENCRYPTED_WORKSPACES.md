# Encrypted workspace homes

Workspace policy has two independent, additive settings:

```ini
PASSWORD=separate
HOME_ENCRYPTION=fscrypt
ON_LEAVE=keep
```

`ON_LEAVE=keep` retains applications, VPN services and unlocked files. With
`close`, activation of a virtual terminal alone does not close the source when
entering a managed child. The controller checks the captured compositor and
active login. A newly started protected child must also report its startup lock.
The host polls for up to 20 seconds while still servicing other sessions.
If the destination exits, loses the seat or times out, the source is retained.
The startup response confirms activation only. It does not confirm that all
shell components have loaded. For a main login the controller checks the active
logind session because its compositor is outside the child registry.
The ordinary journal then closes its applications, registered workers and network
services. Storage closure requires the fscrypt v2 key to be absent in the kernel.
Busy files retain the runtime receipt and are retried; neither a successful tool
exit nor a stopped compositor is sufficient. Restart reconciliation checks homes
before retiring the remaining network receipts too.

If only the permissions of a verified home have changed, closure remains
pending. The controller reports the UID and observed mode. An administrator
should inspect the account and directory and restore mode `0700` only after
confirming the change is appropriate. The running controller retries closure
without closing DNS twice. If restart recovery already stopped with a retained
receipt, retry recovery after correcting the mode. A different owner, device,
inode or encryption policy requires separate review. Keep the original receipt.

For interrupted creation, the privileged provisioning library provides
`AccountProvisioner.retry_home_close(name)` for the expired account before
publication. It checks for existing settings, family membership, a workspace
name and running processes before attempting the verified lock. Successful
closure leaves the account expired and the provisioning state intact for review.

The main workspace is signed out through the login manager. Changing its leave
policy to `close` is refused; automatic child retirement does not replace a main
login-manager session. Existing policies omit both new defaults when serialized,
so existing receipt contents and behavior remain stable.

## Password and storage lifecycle

One separately chosen workspace password authenticates entry and protects the
fscrypt login protector. No separate recovery passphrase is generated. The home
must be newly created and empty. The account remains expired during preparation;
its skeleton and any installed provisioning callback run only after encryption is
active, then its key is removed before account activation. A partial encrypted
creation retains the expired account and protector for administrator recovery.

The compositor starts locked and keeps its early log in the private runtime
directory. Normal clients start only after PAM succeeds and the maintained
`fscrypt unlock` CLI opens the home as the actual account. Returning to a kept
workspace always repeats PAM authentication, then accepts its already present
kernel key without invoking the unlock tool again. Policy and key status come
from the account's actual fscrypt v2 directory. A successful unlock command is
also followed by that kernel check. The locker gets no
additional privilege and does not open a second logind session. The maintained
PAM password module rewraps the login protector during ordinary `passwd` changes.
An administrator password reset without the old password is not recovery of the
old encrypted files. Losing the only passphrase loses access unless another key
has separately been retained. Reinstalling an OS also requires the protector
metadata; a copied ciphertext directory alone is not a complete backup.

Encryption covers file contents and names, not all metadata or the rest of the
system. A running workspace intentionally keeps its files unlocked. This is home
encryption, not full-disk encryption.

## Provisioning and prerequisites

Install the distribution's `fscrypt` and `libpam-fscrypt` packages, initialize
fscrypt v2 configuration and the filesystem metadata, and enable its maintained
password PAM profile. The optional `profile-encryption-runtime` component
installs `karyo-workspace-fscrypt`, a password-only pam-auth-update profile. In a
fresh distribution image, select it instead of the full `fscrypt` PAM profile:

```sh
pam-auth-update --package --disable fscrypt --enable karyo-workspace-fscrypt
```

This explicit integration step is not run by an ordinary DE package install.
An existing administrator profile may instead use `unlock_only` for its fscrypt
session hook. A generic last-session key-removal hook is refused: it can remove
keys while the controlled workspace still has applications to stop. The
filesystem containing `/home` must support encryption;
filesystem feature preparation belongs to the administrator or installer. The
account helper does not change block-device features or convert populated homes.
It refuses creation when the maintained password integration is unavailable.
The account directory must share its parent's filesystem.

The root-installed Python provisioner accepts `home_encryption="fscrypt"` and
`on_leave="keep"|"close"`. Its optional `prepare_home` callable receives the newly
captured account while the account is expired and the encrypted directory open.
This is an in-process extension for trusted installed provisioning code, not a
caller-selected command, executable, path or password export. Failure closes the
key where possible and retains the new encrypted account for recovery. Never
bake the unlock passphrase into installation media; collect it on the installed
system. Keep image-specific account presets and configuration outside public DE
sources.

The creation dialog offers encryption and leave behavior. Settings changes the
leave behavior through the authorized fixed helper:

```sh
karyo-desktops options lab --on-leave=close
```

## Current validation

Debian 13 with kernel 6.12.117: native account creation, unprivileged unlock,
lock/reopen payload, busy-file refusal and kernel-confirmed absence passed.
The actual C++ locker PAM path passed under an ordinary local account both before
and after an ordinary `passwd` change; the encrypted skeleton was readable after
unlock. Functional Python tests and the C++/Python shared policy corpus pass.
The lock, shell and Settings binaries build natively. Session preferences are
reloaded after unlock; compositor renderer selection still uses the trusted
pre-login defaults while the home is locked.

An installed Debian 13 QA system also passed graphical keep/close switching with
real editor and terminal processes, separate entry passwords, retained process
identities and an unchanged encrypted file across closed-session reopening.
Keeping a workspace retained its kernel key but still required the separate
password on return. Closing it ended the captured applications and manager, then
confirmed key absence and a hidden plaintext filename before opening a new
session with the same password. A completed destination activation is recorded
before source retirement so polling does not attempt another return through an
already closed compositor.

The lifecycle Python suite passes 609 tests with three environment-dependent
skips, including the completed-switch regression. Installed QA used updated
runtime files in the guest; a freshly rebuilt image, new Ubuntu acceptance and
VPN payload during these encrypted leave modes remain separate gates.
