// SPDX-License-Identifier: GPL-3.0-or-later
//! Who shares a clipboard: from a kernel-verified user ID to one local family.
//!
//! These are the read-only ownership rules of the Python profile tools. They are
//! implemented here because the sandboxed broker must neither start a Python
//! process for each request nor accept identities that another process resolved.
use std::path::{Path, PathBuf};

use crate::accounts::{self, Account, Accounts};
use crate::error::{Error, Result};
use crate::ownership::{self, Ownership};
use crate::trusted::{self, Generation};

/// All members in configured order. Selections are keyed by this exact value.
pub type Family = Vec<Account>;

/// Decides who shares, from metadata that the requesting user cannot change.
pub trait Resolver: Send + Sync + 'static {
    /// Equal only while the metadata behind earlier decisions is unchanged.
    type Epoch: PartialEq + Send;

    /// `None` is an outsider. An error means that the metadata itself cannot be
    /// trusted, so nothing that was shared earlier may be served any more.
    fn resolve(&self, uid: u32) -> Result<(Self::Epoch, Option<Family>)>;
}

/// The family of one user ID, provided that every member is an unambiguous
/// ordinary login account. A missing, duplicate or disabled member disables
/// sharing for the whole family.
pub fn members(uid: u32, database: &[u8], ownership: &Ownership) -> Option<Family> {
    let accounts = Accounts::parse(database)?;
    let caller = accounts.by_uid(uid)?;
    let names = ownership.shared_family(&caller.name)?;
    names.iter().map(|name| accounts.account(name)).collect()
}

/// The generation of the account database and the parsed ownership rules.
#[derive(Debug, PartialEq)]
pub struct Epoch(Generation, Ownership);

/// Root-owned files of this system, read again for every decision.
pub struct LocalFamilies {
    passwd: PathBuf,
    /// Current and legacy configuration directory.
    configuration: [PathBuf; 2],
}

impl LocalFamilies {
    /// The installed locations. The broker deliberately has no option,
    /// environment variable or request field that selects others.
    pub fn system() -> Self {
        Self::at("/etc/passwd", "/etc/karyo", "/etc/openkaryon")
    }

    /// Root-owned fixtures in tests.
    pub fn at(
        passwd: impl AsRef<Path>,
        current: impl AsRef<Path>,
        legacy: impl AsRef<Path>,
    ) -> Self {
        Self {
            passwd: passwd.as_ref().to_owned(),
            configuration: [current.as_ref().to_owned(), legacy.as_ref().to_owned()],
        }
    }

    /// Only a missing current file selects the legacy one. An unsafe or invalid
    /// file is an error and never falls back.
    fn ownership(&self) -> Result<Ownership> {
        for path in &self.configuration {
            let content = trusted::directory(path).and_then(|directory| {
                trusted::read_in(&directory, "desktops.conf", ownership::MAX_BYTES)
            });
            match content {
                Err(error) if error.is_not_found() => {}
                content => {
                    let text = String::from_utf8(content?)
                        .map_err(|_| Error::Invalid("Desktop configuration is not UTF-8"))?;
                    return Ownership::parse(&text);
                }
            }
        }
        Ok(Ownership::default())
    }
}

impl Resolver for LocalFamilies {
    type Epoch = Epoch;

    fn resolve(&self, uid: u32) -> Result<(Epoch, Option<Family>)> {
        let generation = Generation::of(&self.passwd)?;
        let ownership = self.ownership()?;
        let database = trusted::read(&self.passwd, accounts::MAX_BYTES)?;
        let family = members(uid, &database, &ownership);
        if Generation::of(&self.passwd)? != generation {
            return Err(Error::Invalid("Accounts changed during clipboard authorization"));
        }
        Ok((Epoch(generation, ownership), family))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ACCOUNTS: &str = "home:x:1001:1001::/home/home:/bin/sh\n\
                            work:x:1002:1002::/home/work:/bin/sh\n\
                            other:x:1003:1003::/home/other:/bin/sh\n";

    fn names(uid: u32, database: &str, ownership: &str) -> Option<Vec<String>> {
        let ownership = Ownership::parse(ownership).unwrap();
        let family = members(uid, database.as_bytes(), &ownership)?;
        Some(family.into_iter().map(|account| account.name).collect())
    }

    #[test]
    fn members_resolve_to_one_identical_family() {
        let ownership = "home work\nother\n";
        let family = names(1001, ACCOUNTS, ownership).unwrap();
        assert_eq!(family, ["home", "work"]);
        assert_eq!(names(1002, ACCOUNTS, ownership), Some(family));
        for outsider in [0, 1000, 1003, 1004, 65534, u32::MAX] {
            assert_eq!(names(outsider, ACCOUNTS, ownership), None);
        }
        assert_eq!(names(1001, ACCOUNTS, ""), None);
    }

    #[test]
    fn one_unusable_member_disables_the_family_but_no_other() {
        let ownership = "home work\nother child\n";
        let child = "child:x:1004:1004::/home/child:/bin/sh\n";
        let accounts = format!("{ACCOUNTS}{child}");
        for (from, to) in [
            ("work:x:1002", "gone:x:1002"),
            ("work:x:1002", "work:x:1001"),
            ("/home/work:/bin/sh", "/home/work:/usr/sbin/nologin"),
        ] {
            let accounts = accounts.replace(from, to);
            assert_eq!(names(1001, &accounts, ownership), None, "{to}");
            assert_eq!(names(1002, &accounts, ownership), None, "{to}");
            assert_eq!(names(1004, &accounts, ownership).unwrap(), ["other", "child"]);
        }
    }
}
