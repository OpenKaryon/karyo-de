// SPDX-License-Identifier: GPL-3.0-or-later
//! Ordinary login accounts in the local account database.
use crate::error::{Error, Result};
use crate::text::{self, MAX_INTEGER_DIGITS};
use crate::{policy, unicode};
use std::ops::Range;
use std::path::Path;

const MAX_RECORD_BYTES: usize = 8192;

const ORDINARY_UIDS: Range<u64> = 1000..65534;

/// An account that can own or be a workspace.
#[derive(Debug)]
pub struct Account<'a> {
    /// The login name.
    pub name: &'a str,
    /// The home directory.
    pub home: &'a str,
    gecos: &'a str,
}

impl<'a> Account<'a> {
    /// The full name in the GECOS field, or the login name without one.
    pub fn caption(&self) -> Result<&'a str> {
        let full_name = self.gecos.split(',').next().unwrap_or_default();
        match text::strip(full_name) {
            "" => Ok(self.name),
            full_name => policy::label(full_name),
        }
    }
}

/// The parsed account database. Other directory services do not count as local.
#[derive(Debug)]
pub struct LocalAccounts<'a> {
    records: Vec<Record<'a>>,
}

impl<'a> LocalAccounts<'a> {
    /// Reads every record. Only a record that breaks a general limit is an error at this point.
    pub fn parse(content: &'a str) -> Result<Self> {
        let records = content.split_inclusive('\n').map(Record::parse);
        Ok(Self {
            records: records.collect::<Result<_>>()?,
        })
    }

    /// The only account with a name. Its user ID has to be unique too.
    pub fn account(&self, name: &str) -> Result<Account<'a>> {
        policy::check_account_name(name)?;
        let mut matches = self.records.iter().filter(|record| record.name == name);
        let (Some(record), None) = (matches.next(), matches.next()) else {
            return Err(Error::Invalid("Desktop account is missing or ambiguous"));
        };
        let Some(account) = record.login_account()? else {
            return Err(Error::Invalid("Desktop accounts must be ordinary login accounts"));
        };
        let same_uid = self.records.iter().filter(|other| other.uid == record.uid);
        if same_uid.count() != 1 {
            return Err(Error::Invalid("A desktop account must have a unique local user ID"));
        }
        Ok(account)
    }

    /// The only account with an ordinary user ID.
    pub fn by_uid(&self, uid: u32) -> Result<Account<'a>> {
        let uid = u64::from(uid);
        if !ORDINARY_UIDS.contains(&uid) {
            return Err(Error::Invalid("Only ordinary local users can own desktops"));
        }
        let mut matches = self.records.iter().filter(|record| record.uid == Some(uid));
        let (Some(record), None) = (matches.next(), matches.next()) else {
            return Err(Error::Invalid("Desktop caller has no unique local account"));
        };
        self.account(record.name)
    }
}

/// One line of the database. Unusual lines are common and matter only to the account they name.
#[derive(Debug)]
struct Record<'a> {
    name: &'a str,
    /// Name, password, user ID, group ID, GECOS, home directory and shell of a complete record.
    fields: Option<[&'a str; 7]>,
    /// The number in the user ID field, if there is one.
    uid: Option<u64>,
}

impl<'a> Record<'a> {
    /// Splits a line, which includes its line feed.
    fn parse(line: &'a str) -> Result<Self> {
        if line.len() > MAX_RECORD_BYTES || line.contains('\0') {
            return Err(Error::Invalid("Invalid or oversized local account record"));
        }
        let line = line.strip_suffix('\n').unwrap_or(line);
        let fields: Vec<&str> = line.split(':').collect();
        let name = fields[0];
        let fields = <[&str; 7]>::try_from(fields).ok();
        let uid = match fields {
            Some([_, _, uid, ..]) => number(uid)?,
            None => None,
        };
        Ok(Self { name, fields, uid })
    }

    /// The account of this record, if an ordinary user can log in with it.
    fn login_account(&self) -> Result<Option<Account<'a>>> {
        let Some([name, _, _, gid, gecos, home, shell]) = self.fields else {
            return Ok(None);
        };
        let ordinary = self.uid.is_some_and(|uid| ORDINARY_UIDS.contains(&uid))
            && number(gid)?.is_some_and(|gid| gid <= u64::from(u32::MAX))
            && home.starts_with('/')
            && shell.starts_with('/')
            && !refuses_login(shell);
        Ok(ordinary.then_some(Account { name, home, gecos }))
    }
}

/// Whether a shell only turns logins away.
fn refuses_login(shell: &str) -> bool {
    let name = Path::new(shell).file_name();
    name.is_some_and(|name| name == "nologin" || name == "false")
}

/// `int(field)` if `field.isdecimal()`. A value too large for any ID saturates and stays invalid.
fn number(field: &str) -> Result<Option<u64>> {
    let digits: Option<Vec<u32>> = field.chars().map(unicode::decimal_digit).collect();
    let Some(digits) = digits.filter(|digits| !digits.is_empty()) else {
        return Ok(None);
    };
    if digits.len() > MAX_INTEGER_DIGITS {
        return Err(Error::Invalid("Local account record has an oversized number"));
    }
    let mut value = 0_u64;
    for digit in digits {
        value = value.saturating_mul(10).saturating_add(u64::from(digit));
    }
    Ok(Some(value))
}

#[cfg(test)]
mod tests {
    use super::*;

    const MAIN: &str = "main:x:1000:1000:Main,,,:/home/main:/bin/bash\n";
    const WORK: &str = "work:x:1001:1001::/home/work:/bin/sh";

    /// Whether user ID 1001 has an account in a database of `main`, a record and other lines.
    fn is_found(record: &str, others: &str) -> bool {
        let content = format!("{MAIN}{record}\n{others}");
        let accounts = LocalAccounts::parse(&content);
        accounts.is_ok_and(|accounts| accounts.by_uid(1001).is_ok())
    }

    #[test]
    fn an_account_is_found_by_user_id_and_by_name() {
        let content = format!("root:x:0:0::/:/bin/sh\n{MAIN}{WORK}");
        let accounts = LocalAccounts::parse(&content).unwrap();
        assert_eq!(accounts.by_uid(1000).unwrap().name, "main");
        assert_eq!(accounts.by_uid(1001).unwrap().home, "/home/work");
        assert_eq!(accounts.account("work").unwrap().name, "work");
        for uid in [0, 999, 1002, 65534, u32::MAX] {
            assert!(accounts.by_uid(uid).is_err(), "{uid}");
        }
        for name in ["root", "missing", "", "wo:rk"] {
            assert!(accounts.account(name).is_err(), "{name}");
        }
    }

    #[test]
    fn numbers_follow_python() {
        for (field, value) in [("0", 0), ("0001001", 1001), ("\u{661}\u{660}", 10)] {
            assert_eq!(number(field).unwrap(), Some(value), "{field}");
        }
        for field in ["", "+1", "-1", " 1", "1_0", "1.0", "0x1", "\u{b2}"] {
            assert_eq!(number(field).unwrap(), None, "{field}");
        }
        assert_eq!(number(&"9".repeat(4300)).unwrap(), Some(u64::MAX));
        assert!(number(&"0".repeat(4301)).is_err());
    }

    #[test]
    fn a_login_account_needs_valid_ids_paths_and_shell() {
        let accepted = [
            "0::/h:/bin/sh",
            "4294967295::/:/bin/sh\r",
            "1::/h:/opt/nologin-shell",
            "1::/h:/bin/false/..",
        ];
        for tail in accepted {
            assert!(is_found(&format!("work:x:1001:{tail}"), ""), "{tail}");
        }
        let refused = [
            "4294967296::/h:/bin/sh",
            "::/h:/bin/sh",
            "-1::/h:/bin/sh",
            "1::h:/bin/sh",
            "1:::/bin/sh",
            "1::/h:",
            "1::/h:sh",
            "1::/h:/usr/sbin/nologin",
            "1::/h://bin//false/./",
            "1::/h",
            "1::/h:/bin/sh:",
        ];
        for tail in refused {
            assert!(!is_found(&format!("work:x:1001:{tail}"), ""), "{tail}");
        }
    }

    #[test]
    fn only_lines_about_the_account_can_invalidate_it() {
        let unrelated = "\n+::::::\nincomplete:x:1001\na:x:1000::::\nb:x:1000::::\n";
        assert!(is_found(WORK, unrelated));
        let ambiguous = [
            "alias:x:01001::::",
            "work:x:1002:1::/h:/bin/sh",
            "work",
            "work:x:1001:1001::/home/work",
        ];
        for others in ambiguous {
            assert!(!is_found(WORK, others), "{others:?}");
        }
    }

    #[test]
    fn every_line_is_bounded_including_its_line_feed() {
        let line = "a".repeat(8191);
        assert!(is_found(WORK, &format!("{line}\n")));
        assert!(is_found(WORK, &format!("{line}a")));
        assert!(!is_found(WORK, &format!("{line}a\n")));
        assert!(!is_found(WORK, "a:\0"));
        let digits = "1".repeat(4300);
        assert!(is_found(WORK, &format!("a:x:{digits}::::")));
        assert!(!is_found(WORK, &format!("a:x:{digits}1::::")));
    }

    #[test]
    fn a_caption_is_the_full_name_or_the_login_name() {
        let caption = |gecos: &str| {
            let (name, home) = ("work", "/");
            let account = Account { name, home, gecos };
            account.caption().map(str::to_string)
        };
        assert_eq!(caption(" Lab ,Room 1").unwrap(), "Lab");
        assert_eq!(caption("\tLab\u{1f}\u{2028}").unwrap(), "Lab");
        assert_eq!(caption(" ,Room 1").unwrap(), "work");
        assert!(caption("La\tb").is_err());
        assert!(caption(&"a".repeat(81)).is_err());
    }
}
