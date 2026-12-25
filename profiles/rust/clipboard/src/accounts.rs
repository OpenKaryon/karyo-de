// SPDX-License-Identifier: GPL-3.0-or-later
//! `passwd` rules, read-only: `karyo_profiles.credentials.LocalAccounts`.
//!
//! Lookups return `None` for everything that is not one unambiguous ordinary
//! login account. The caller treats every such account as an outsider.
use std::ffi::OsStr;
use std::path::Path;

use crate::ownership::is_account_name;

pub const MAX_BYTES: usize = 4 * 1024 * 1024;
const MAX_LINE: usize = 8192;

/// The complete identity of a member. A selection belongs to one exact list of
/// these, so a reused name or user ID never inherits it.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Account {
    pub name: String,
    pub uid: u32,
    pub gid: u32,
    pub home: String,
    pub shell: String,
}

/// One validated snapshot of the local account database. Records are scanned in
/// place, so even a database of the maximum size needs no further memory.
pub struct Accounts<'a>(&'a str);

impl<'a> Accounts<'a> {
    /// A single malformed record makes the whole snapshot unusable.
    pub fn parse(database: &'a [u8]) -> Option<Self> {
        if database.len() > MAX_BYTES || database.contains(&0) {
            return None;
        }
        let text = std::str::from_utf8(database).ok()?;
        // Python would also read other Unicode digits as a user ID. Such a
        // record could hide an alias, so it is refused instead of skipped.
        let valid = text
            .split_inclusive('\n')
            .all(|line| line.len() <= MAX_LINE && user_id(line).is_none_or(str::is_ascii));
        valid.then_some(Self(text))
    }

    /// The only account with this user ID.
    pub fn by_uid(&self, uid: u32) -> Option<Account> {
        let mut names = self.holders(uid);
        match (names.next(), names.next()) {
            (Some(name), None) => self.account(name),
            _ => None,
        }
    }

    /// The only account with this name, which must not share its user ID.
    pub fn account(&self, name: &str) -> Option<Account> {
        if !is_account_name(name) {
            return None;
        }
        let mut records = self.0.split('\n').filter(|line| record_name(line) == name);
        let (Some(record), None) = (records.next(), records.next()) else {
            return None;
        };
        let account = login_account(record)?;
        (self.holders(account.uid).count() == 1).then_some(account)
    }

    /// The names of all complete records with this user ID.
    fn holders(&self, uid: u32) -> impl Iterator<Item = &'a str> {
        self.0
            .split('\n')
            .filter(move |line| user_id(line).and_then(decimal) == Some(uid))
            .map(record_name)
    }
}

fn record_name(line: &str) -> &str {
    line.split(':').next().unwrap_or_default()
}

/// The user ID field, if the record has the seven fields of `passwd`.
fn user_id(line: &str) -> Option<&str> {
    let mut fields = line.split(':');
    if fields.clone().count() == 7 {
        fields.nth(2)
    } else {
        None
    }
}

fn login_account(record: &str) -> Option<Account> {
    let fields: Vec<&str> = record.split(':').collect();
    let [name, _, uid, gid, _, home, shell] = fields[..] else {
        return None;
    };
    let (uid, gid) = (decimal(uid)?, decimal(gid)?);
    let program = Path::new(shell).file_name().and_then(OsStr::to_str);
    let ordinary = (1000..65534).contains(&uid)
        && home.starts_with('/')
        && shell.starts_with('/')
        && !matches!(program, Some("nologin" | "false"));
    ordinary.then(|| Account {
        name: name.to_owned(),
        uid,
        gid,
        home: home.to_owned(),
        shell: shell.to_owned(),
    })
}

/// `u32::from_str` alone would also accept a leading plus sign.
fn decimal(field: &str) -> Option<u32> {
    if field.bytes().all(|byte| byte.is_ascii_digit()) {
        field.parse().ok()
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const HOME: &str = "home:x:1001:1001:Home:/home/home:/bin/sh\n";

    /// Resolve user ID 1001 in a database that consists of these records.
    fn caller(records: &str) -> Option<Account> {
        Accounts::parse(records.as_bytes())?.by_uid(1001)
    }

    #[test]
    fn an_ordinary_login_account_keeps_its_complete_identity() {
        let expected = Account {
            name: "home".into(),
            uid: 1001,
            gid: 1001,
            home: "/home/home".into(),
            shell: "/bin/sh".into(),
        };
        let records = format!("root:x:0:0::/root:/bin/sh\n\n# note\n+::::::\n{HOME}");
        assert_eq!(caller(&records).as_ref(), Some(&expected));
        // A missing final newline and leading zeros are valid.
        let record = "home:x:01001:1001:Home:/home/home:/bin/sh";
        assert_eq!(caller(record), Some(expected));
    }

    #[test]
    fn ambiguous_and_missing_accounts_are_outsiders() {
        assert_eq!(caller(""), None);
        assert_eq!(caller("work:x:1002:1002::/home/work:/bin/sh\n"), None);
        for ambiguous in [
            "alias:x:1001:1001::/home/alias:/bin/sh",
            "home:x:1002:1002::/home/home:/bin/sh",
            // An alias that cannot log in still makes the user ID ambiguous.
            "daemon:x:1001:1::/:/usr/sbin/nologin",
        ] {
            assert_eq!(caller(&format!("{HOME}{ambiguous}\n")), None, "{ambiguous}");
        }
    }

    #[test]
    fn system_no_login_and_incomplete_accounts_are_outsiders() {
        for record in [
            "home:x:1001:1001::/home/home:/usr/sbin/nologin",
            "home:x:1001:1001::/home/home:/bin/false/",
            "home:x:1001:1001::home:/bin/sh",
            "home:x:1001:1001::/home/home:sh",
            "home:x:1001:1001::/home/home:",
            "home:x:1001:4294967296::/home/home:/bin/sh",
            "home:x:1001:-1::/home/home:/bin/sh",
            "home:x:+1001:1001::/home/home:/bin/sh",
            "home:x:1001:1001::/home/home",
            "home:x:1001:1001::/home/home:/bin/sh:extra",
            "ho me:x:1001:1001::/home/home:/bin/sh",
        ] {
            assert_eq!(caller(record), None, "{record}");
        }
        let records = b"low:x:999:999::/:/bin/sh\nhigh:x:65534:1::/:/bin/sh\n";
        let accounts = Accounts::parse(records).unwrap();
        for uid in [0, 999, 65534, u32::MAX] {
            assert_eq!(accounts.by_uid(uid), None);
        }
    }

    #[test]
    fn one_malformed_record_disables_the_whole_database() {
        let long = |length: usize| format!("{HOME}{}\n", "#".repeat(length - 1));
        assert!(caller(&long(MAX_LINE)).is_some());
        assert_eq!(caller(&long(MAX_LINE + 1)), None);
        assert_eq!(caller(&format!("{HOME}nul\0\n")), None);
        let digits = "\u{661}\u{660}\u{660}\u{661}";
        assert_eq!(caller(&format!("{HOME}work:x:{digits}:1::/home/work:/bin/sh\n")), None);
        assert!(Accounts::parse(b"home:x:1001:1001::/home/home:/bin/sh\n\xff\n").is_none());
    }

    #[test]
    fn the_database_size_is_bounded() {
        let line = format!("{}\n", "#".repeat(MAX_LINE - 1));
        let mut database = line.repeat(MAX_BYTES / MAX_LINE).into_bytes();
        assert_eq!(database.len(), MAX_BYTES);
        assert!(Accounts::parse(&database).is_some());
        database.push(b'\n');
        assert!(Accounts::parse(&database).is_none());
    }
}
