// SPDX-License-Identifier: GPL-3.0-or-later
//! Trust checks on real files. Only root can create root-owned fixtures, so run
//! these on a disposable host with `cargo test -- --include-ignored`.
mod common;

use std::fs::{self, OpenOptions, Permissions};
use std::io::Write;
use std::os::unix::fs::{symlink, PermissionsExt};
use std::os::unix::net::UnixListener;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU32, Ordering};
use std::time::{Duration, SystemTime};

use common::{request, TEXT};
use profile_clipboard_broker::broker::Broker;
use profile_clipboard_broker::families::{LocalFamilies, Resolver};
use profile_clipboard_broker::trusted;
use profile_clipboard_broker::wire::{Response, ZERO};

const HOME: &str = "home:x:1001:1001::/home/home:/bin/sh\n";
const WORK: &str = "work:x:1002:1002::/home/work:/bin/sh\n";

/// Below /root, because every parent directory must be root-owned as well.
struct System(PathBuf);

impl System {
    fn new() -> Self {
        static NEXT: AtomicU32 = AtomicU32::new(0);
        let number = NEXT.fetch_add(1, Ordering::Relaxed);
        let root = format!("/root/karyo-clipboard-{}-{number}", std::process::id());
        let system = Self(root.into());
        for directory in ["", "current", "legacy"] {
            fs::create_dir(system.path(directory)).unwrap();
            system.mode(directory, 0o755);
        }
        system.write("passwd", format!("{HOME}{WORK}"));
        system.write("current/desktops.conf", "home work\n");
        system
    }

    fn path(&self, name: &str) -> PathBuf {
        self.0.join(name)
    }

    fn mode(&self, name: &str, mode: u32) {
        fs::set_permissions(self.path(name), Permissions::from_mode(mode)).unwrap();
    }

    /// Replace a file atomically, like the account tools do.
    fn write(&self, name: &str, content: impl AsRef<[u8]>) {
        fs::write(self.path("replacement"), content).unwrap();
        self.mode("replacement", 0o644);
        fs::rename(self.path("replacement"), self.path(name)).unwrap();
    }

    fn families(&self) -> LocalFamilies {
        LocalFamilies::at(self.path("passwd"), self.path("current"), self.path("legacy"))
    }

    fn shares(&self) -> bool {
        matches!(self.families().resolve(1001), Ok((_, Some(family))) if family.len() == 2)
    }

    fn fails(&self) -> bool {
        self.families().resolve(1001).is_err()
    }
}

impl Drop for System {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
#[ignore = "needs root for root-owned fixtures"]
fn epochs_change_with_accounts_and_ownership_but_not_with_comments() {
    let system = System::new();
    let resolve = |uid| system.families().resolve(uid).unwrap();
    let (epoch, family) = resolve(1001);
    assert_eq!(family.as_ref().unwrap().len(), 2);
    assert!(resolve(1002) == (epoch, family));

    let (epoch, outsider) = resolve(1003);
    assert_eq!(outsider, None);
    system.write("current/desktops.conf", "# comment\nhome  work\n");
    assert!(resolve(1001).0 == epoch);
    system.write("current/desktops.conf", "home work other\n");
    assert!(resolve(1001).0 != epoch);
    system.write("current/desktops.conf", "home work\n");
    assert!(resolve(1001).0 == epoch);
    system.write("passwd", format!("{HOME}{WORK}"));
    assert!(resolve(1001).0 != epoch);
}

#[test]
#[ignore = "needs root for root-owned fixtures"]
fn an_ambiguous_member_excludes_the_family_and_drops_its_selection() {
    let system = System::new();
    let broker = Broker::new(system.families());
    let get = |uid| broker.exchange(uid, request(b'G', &ZERO, b"")).unwrap();
    broker.exchange(1001, request(b'U', &ZERO, TEXT)).unwrap();
    assert_eq!(get(1002).body(), TEXT);

    // The same file, so only its times show the change. A file system can give
    // writes within one clock tick the same time, so this sets a later one.
    let mut passwd = OpenOptions::new().append(true).open(system.path("passwd")).unwrap();
    passwd.write_all(b"alias:x:1002:1002::/home/alias:/bin/sh\n").unwrap();
    passwd.set_modified(SystemTime::now() + Duration::from_secs(1)).unwrap();
    assert_eq!(get(1002), Response::Excluded);
    assert_eq!(get(1001), Response::Excluded);

    // Repairing the accounts does not bring the old selection back.
    system.write("passwd", format!("{HOME}{WORK}"));
    assert_eq!(get(1001), Response::Empty);
}

#[test]
#[ignore = "needs root for root-owned fixtures"]
fn an_unsafe_account_database_is_an_error() {
    let system = System::new();
    assert!(system.shares());
    for mode in [0o664, 0o646, 0o666] {
        system.mode("passwd", mode);
        assert!(system.fails(), "{mode:o}");
    }
    system.mode("passwd", 0o644);
    assert!(system.shares());

    fs::rename(system.path("passwd"), system.path("target")).unwrap();
    assert!(system.fails());
    symlink(system.path("target"), system.path("passwd")).unwrap();
    assert!(system.fails());
    fs::remove_file(system.path("passwd")).unwrap();
    fs::create_dir(system.path("passwd")).unwrap();
    assert!(system.fails());
}

#[test]
#[ignore = "needs root for root-owned fixtures"]
fn only_missing_current_ownership_selects_the_legacy_file() {
    let system = System::new();
    system.write("legacy/desktops.conf", "home work\n");
    for invalid in [&b"home home\n"[..], b"home work\nother work\n", b"\xff", b"home\0work"] {
        system.write("current/desktops.conf", invalid);
        assert!(system.fails(), "{invalid:?}");
    }
    system.write("current/desktops.conf", "#".repeat(64 * 1024 + 1));
    assert!(system.fails());
    system.write("current/desktops.conf", "");
    assert!(!system.fails() && !system.shares());

    system.write("current/desktops.conf", "home work\n");
    system.mode("current/desktops.conf", 0o666);
    assert!(system.fails());
    fs::remove_file(system.path("current/desktops.conf")).unwrap();
    symlink(system.path("legacy/desktops.conf"), system.path("current/desktops.conf")).unwrap();
    assert!(system.fails());
    fs::remove_file(system.path("current/desktops.conf")).unwrap();
    assert!(system.shares());

    // An unsafe current directory is refused even if it contains no file.
    system.mode("current", 0o777);
    assert!(system.fails());
    fs::remove_dir(system.path("current")).unwrap();
    assert!(system.shares());
    symlink(system.path("legacy"), system.path("current")).unwrap();
    assert!(system.fails());
    fs::remove_file(system.path("current")).unwrap();
    fs::remove_dir_all(system.path("legacy")).unwrap();
    assert!(!system.fails() && !system.shares());
}

#[test]
#[ignore = "needs root for root-owned fixtures"]
fn the_socket_must_be_public_and_reached_through_safe_directories() {
    let system = System::new();
    let path = system.path("current/clipboard.sock");
    let _listener = UnixListener::bind(&path).unwrap();
    system.mode("current/clipboard.sock", 0o666);
    assert!(trusted::require_socket(&path).is_ok());

    system.mode("current/clipboard.sock", 0o600);
    assert!(trusted::require_socket(&path).is_err());
    system.mode("current/clipboard.sock", 0o666);
    symlink(&path, system.path("link.sock")).unwrap();
    assert!(trusted::require_socket(&system.path("link.sock")).is_err());
    assert!(trusted::require_socket(&system.path("passwd")).is_err());
    assert!(trusted::require_socket(&system.path("missing.sock")).is_err());

    assert!(trusted::directory(&system.path("current")).is_ok());
    assert!(trusted::directory(&system.path("legacy/../current")).is_err());
    assert!(trusted::directory(Path::new("relative")).is_err());
    system.mode("current", 0o775);
    assert!(trusted::directory(&system.path("current")).is_err());
    assert!(trusted::require_socket(&path).is_err());
}
