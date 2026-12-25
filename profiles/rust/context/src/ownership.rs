// SPDX-License-Identifier: GPL-3.0-or-later
//! Account families in `desktops.conf`.
use crate::error::{Error, Result};
use crate::{policy, text};
use std::collections::HashMap;

/// The owner of every account that is in a family.
#[derive(Debug)]
pub struct Ownership<'a> {
    owners: HashMap<&'a str, &'a str>,
}

impl<'a> Ownership<'a> {
    /// Reads one family per line, its owner first. `#` starts a comment.
    pub fn parse(content: &'a str) -> Result<Self> {
        if content.contains('\0') {
            return Err(Error::Invalid("Desktop configuration contains NUL"));
        }
        let mut owners = HashMap::new();
        for line in text::lines(content) {
            let names = line.split('#').next().unwrap_or_default();
            let family: Vec<&str> = text::words(names).collect();
            for name in &family {
                policy::check_account_name(name)?;
                if owners.insert(*name, family[0]).is_some() {
                    return Err(Error::Invalid("A desktop account must occur exactly once"));
                }
            }
        }
        Ok(Self { owners })
    }

    /// The owner of an account, which is the account itself outside every family.
    pub fn owner<'b>(&'b self, name: &'b str) -> &'b str {
        self.owners.get(name).copied().unwrap_or(name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn families_keep_their_owner_and_stay_independent() {
        let families = "# owner first\n main work\tlab # note\n\nother\u{1f}project\u{2028}alone";
        let ownership = Ownership::parse(families).unwrap();
        for name in ["main", "work", "lab"] {
            assert_eq!(ownership.owner(name), "main");
        }
        for name in ["other", "project"] {
            assert_eq!(ownership.owner(name), "other");
        }
        for name in ["alone", "note", "outside"] {
            assert_eq!(ownership.owner(name), name);
        }
    }

    #[test]
    fn one_ambiguous_or_unsafe_entry_invalidates_the_file() {
        let refused = [
            "main main",
            "main work\nother work",
            "main work\nwork nested",
            "main work\nother -option",
            "main работа",
            "\u{feff}main work",
            "main work\n# \0",
        ];
        for content in refused {
            assert!(Ownership::parse(content).is_err(), "{content:?}");
        }
    }
}
