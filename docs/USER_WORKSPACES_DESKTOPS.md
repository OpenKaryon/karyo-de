# Users, workspaces and desktops

The user-facing hierarchy is User → Workspace → Desktop. A user is an
independent person and administration boundary. Each workspace has a distinct
ordinary Linux account, home directory, application state and captured network
and resolver. Desktops within a workspace group windows; they share that
workspace's applications, files and network. Installing system packages remains
system-wide. Internal desktop-* helper names remain compatible interfaces.

## Names and account creation

The workspace creation API accepts a display name independently from the
home-folder basename. A blank basename uses the existing unique account-name
allocator. An explicit basename is also the technical login and is not changed
when a workspace is renamed. Display overrides live in root-owned
/etc/karyo/workspace-names.json; they do not alter captured account, home or
network identities. Existing display names remain the fallback.

`karyo-desktops user-add` creates an independent user with a new singleton
family and Home label. The default role is standard user; administrator role
explicitly adds sudo membership. No caller's supplementary groups, password,
browser data or personal home contents are inherited. New home directories have
mode 0700. This entry uses a distinct fixed auth_admin polkit action; ordinary
workspace operations remain restricted to the caller's existing family.

Account creation stages a locked, expired account and publishes its policy
before enabling the login. An interrupted activation retains uncertain state;
rollback applies only to the same captured new, expired account/home. User
passwords travel through stdin, never command-line arguments or display-name
metadata. A user's login password does not require locking their Home workspace
again after the display manager has authenticated that login.

Home-directory encryption is a separate capability and is not claimed by this
account-management change. Installing source/runtime payloads does not migrate
existing user homes or accept newly built packages on personal systems.

## Window desktops and terminal presentation

The panel provides separate Workspaces and Desktops menus. Add desktop creates
a window group within the current workspace. Win+Tab and Win+Shift+Tab cycle
these groups; Ctrl+Alt+Left/Right switches isolated workspaces through the existing
authorized account helper. Alt+Tab continues to switch windows, and Shift+Tab
retains normal form navigation. Each workspace saves its desktop names in its
own ~/.config/karyo/desktops.json. A new session restores the names and count,
not the previously running applications.

The shell observes actual compositor events through ext-workspace-v1. On stock
labwc without creation capability, it atomically updates the session-local
generated configuration and requests a reload of that same compositor. The
compositor confirms the new group before its names become persistent. Invalid
saved preferences are retained for repair and login falls back to one desktop.

Bash started normally by Karyo Terminal shows ownerLogin[Workspace]: followed
by the directory. Labels are printed as literal data. Real UID, USER, HOME,
process permissions and account separation remain unchanged. The next prompt
reflects workspace renaming. Explicit commands and other shells retain their
normal startup; KARYO_PROMPT_DISABLE=1 opts out of this presentation.

## Optional owner-password authentication for sudo

The separate profile-owner-sudo-runtime component provides pam_karyo_owner and
the administrator command karyo-owner-sudo. Installation is inactive. After
installing the accounts component and module, an administrator enables it with
`sudo karyo-owner-sudo enable`; `sudo karyo-owner-sudo disable` restores the
original selection. Builder includes an optional profile_owner_sudo recipe.
Do not remove the module while its policy is enabled; the package removal hook
disables the exact owned policy first and refuses modified administrator files.

For a mapped child workspace, sudo authenticates the family owner's current
password through the original system sudo PAM authentication/account stack.
The outer invoking PAM user, sudoers authorization, timestamp and audit identity
remain the technical workspace account. A separate workspace entry password
does not become its administration password. Independent users authenticate
their own passwords and retain their standard/administrator authorization.
No password hash is copied by this module and no passwordless rule is added.
The original /etc/pam.d/sudo and sudo-i, common-auth and common-account remain
unchanged. Exact root-owned mapping selects the owner, never an environment
variable or caller-supplied username. Existing administrator policy files are
preserved when they differ from the owned opt-in content.

Native Debian and Ubuntu checks cover real user creation and private homes,
actual sudo authentication and password changes, independent users, the Bash
presentation, and stock-compositor window visibility and desktop persistence.
These are source/runtime checks in disposable environments; no existing user
installation or ISO is upgraded by them.
