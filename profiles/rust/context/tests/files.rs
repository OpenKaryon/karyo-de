// SPDX-License-Identifier: GPL-3.0-or-later
//! Which files are trusted, checked with files that every Debian system has. Neither root nor an
//! ordinary user needs preparation. `profiles/tests/test_rust_context_files.py` adds root-owned
//! fixtures, which the Python metadata helpers have to judge the same way.
use karyo_workspace_context::{Error, Sources};
use std::fs::{self, Permissions};
use std::io::ErrorKind;
use std::os::unix::fs::{symlink, PermissionsExt};
use std::path::{Path, PathBuf};

const DATABASE: &str = "/etc/passwd";

/// Debian policy reserves this path for a directory that does not exist.
const MISSING: &str = "/nonexistent";

/// A new empty directory that everybody can write to, whoever runs the tests.
fn shared_directory(name: &str) -> PathBuf {
    let path = Path::new(env!("CARGO_TARGET_TMPDIR")).join(name);
    if path.exists() {
        fs::remove_dir_all(&path).unwrap();
    }
    fs::create_dir(&path).unwrap();
    fs::set_permissions(&path, Permissions::from_mode(0o777)).unwrap();
    path
}

#[test]
fn missing_configuration_has_defaults() {
    // The first directory exists but holds neither file.
    let snapshot = Sources::new(DATABASE, "/etc", MISSING).read().unwrap();
    assert!(snapshot.accounts == fs::read_to_string(DATABASE).unwrap());
    assert_eq!(snapshot.ownership, "");
    assert_eq!(snapshot.names, "{}");
}

#[test]
fn an_ambiguous_path_is_an_error_and_not_a_missing_directory() {
    for directory in ["", "etc", "/etc/../etc", "/nonexistent/.."] {
        let result = Sources::new(DATABASE, directory, MISSING).read();
        assert!(matches!(result, Err(Error::Invalid(_))), "{directory:?}");
    }
}

#[test]
fn an_unreadable_directory_is_an_error_and_not_a_missing_one() {
    let home = Path::new("/root");
    let listing = fs::read_dir(home);
    let denied = listing.is_err_and(|error| error.kind() == ErrorKind::PermissionDenied);
    let result = Sources::new(DATABASE, home.join("karyo-missing"), MISSING).read();
    // Whoever can look into the directory, like root, finds that the configuration is missing.
    assert_eq!(result.is_err(), denied);
}

#[test]
fn a_directory_that_others_control_is_refused() {
    let directory = shared_directory("configuration");
    assert!(Sources::new(DATABASE, directory, MISSING).read().is_err());
}

#[test]
fn a_database_that_is_no_protected_file_is_refused() {
    let directory = shared_directory("database");
    let copy = directory.join("copy");
    fs::copy(DATABASE, &copy).unwrap();
    fs::set_permissions(&copy, Permissions::from_mode(0o666)).unwrap();
    let link = directory.join("link");
    symlink(DATABASE, &link).unwrap();
    for database in [copy, link, "/etc".into(), MISSING.into()] {
        let result = Sources::new(&database, MISSING, MISSING).read();
        assert!(result.is_err(), "{}", database.display());
    }
}
