# Application attention on the taskbar

A red circular badge in the upper-right corner of an application icon shows
the application's visible unread count. It displays at most two digits: 99 and
every larger value are shown as 99, without a plus sign. A request for attention
without a visible numeric count appears as a small red dot in the same corner.
Zero with no attention request removes the badge.

The lower indicator continues to show running or focused window state in its
ordinary colors. Focusing a window alone does not discard an unread count: the
application clears its badge when the relevant activity has been read.

The shell observes the standard com.canonical.Unity.LauncherEntry Update signal
on the current workspace's session bus. It accepts application:// desktop IDs,
count, count-visible and urgent, including partial updates. Progress-only
updates do not request attention. Desktop entries and their existing application
ID aliases map updates to taskbar buttons; no application-specific names or
notification-text heuristics are used.

The model belongs to the shell application, so recreating a panel after output
changes does not lose received badge state. Each unique sender retains its own
state; resetting one sender does not erase another sender's badge. Reports for
the same desktop identity use the largest visible count rather than adding
potential duplicate application-wide totals. Counts matching multiple aliases
of one taskbar application are combined in the same way. A sender's
state is removed when its bus connection disappears. Only desktop IDs and badge
metadata are kept in memory, not message contents or credentials. The model
does not merge workspace buses or change service/network isolation.

For compatibility with older clients, the shell claims com.canonical.Unity when
it is available, without replacing an existing owner or changing desktop identity.
The shell package includes the ordinary libunity9 client library: older Electron
versions load it dynamically before publishing badge updates. Modern clients
can emit the same protocol directly. This compatibility name does not implement
the other Unity desktop services.

Native tests cover D-Bus count/urgency updates, partial resets, sender cleanup,
multiple senders, the actual stock legacy client library, two-digit saturation,
numeric changes, dot fallback and badge rendering with the unchanged lower
indicator in idle/running/focused states on Debian and Ubuntu. Application account login
and real incoming messages remain installation-level checks; these tests use
only neutral fixture applications, without user accounts or message traffic.

Protocol reference: [Electron's launcher entry implementation](https://github.com/electron/electron/blob/main/shell/browser/linux/launcher_entry.cc).
The Karyo receiver is original code; no external client implementation is bundled.
