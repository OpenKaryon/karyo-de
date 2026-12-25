// SPDX-License-Identifier: GPL-3.0-or-later
//! `desktops.conf` rules, read-only: `karyo_profiles.model.Ownership`.
use std::collections::HashSet;

use crate::error::{Error, Result};

pub const MAX_BYTES: usize = 64 * 1024;

/// Validated families. Equality is the ownership part of an epoch, so comments
/// and spacing do not invalidate shared selections.
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub struct Ownership {
    families: Vec<Vec<String>>,
}

impl Ownership {
    /// One invalid or repeated name makes the whole configuration unusable.
    pub fn parse(text: &str) -> Result<Self> {
        if text.len() > MAX_BYTES || text.contains('\0') {
            return Err(Error::Invalid("Desktop configuration is too large or contains NUL"));
        }
        let mut seen = HashSet::new();
        let mut families = Vec::new();
        for line in text.split(is_line_boundary) {
            let names = line.split('#').next().unwrap_or_default();
            let mut family = Vec::new();
            for name in names.split(is_space).filter(|name| !name.is_empty()) {
                if !is_account_name(name) {
                    return Err(Error::Invalid("Invalid local desktop account name"));
                }
                if !seen.insert(name) {
                    return Err(Error::Invalid("A desktop account must occur exactly once"));
                }
                family.push(name.to_owned());
            }
            if !family.is_empty() {
                families.push(family);
            }
        }
        Ok(Self { families })
    }

    pub fn families(&self) -> &[Vec<String>] {
        &self.families
    }

    /// The family of this account, if it has anybody to share with.
    pub fn shared_family(&self, name: &str) -> Option<&[String]> {
        self.families
            .iter()
            .find(|family| family.iter().any(|member| member == name))
            .filter(|family| family.len() > 1)
            .map(Vec::as_slice)
    }
}

/// `[A-Za-z_][A-Za-z0-9_.-]*\$?`, at most 32 characters.
pub fn is_account_name(name: &str) -> bool {
    let mut bytes = name.strip_suffix('$').unwrap_or(name).bytes();
    name.len() <= 32
        && bytes.next().is_some_and(|byte| byte.is_ascii_alphabetic() || byte == b'_')
        && bytes.all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'.' | b'-'))
}

/// The boundaries of Python's `str.splitlines`. CRLF only adds a blank line.
fn is_line_boundary(character: char) -> bool {
    matches!(
        character,
        '\n' | '\r' | '\u{b}' | '\u{c}' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}'
    )
}

/// The separators of Python's `str.split`: White_Space and U+001C to U+001F.
fn is_space(character: char) -> bool {
    character.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&character)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn families_keep_order_and_ignore_comments() {
        let text = "# home first\n home work lab # note\n\nother child\nsingle\n";
        let ownership = Ownership::parse(text).unwrap();
        assert_eq!(ownership.families().len(), 3);
        assert_eq!(ownership.shared_family("lab").unwrap(), ["home", "work", "lab"]);
        assert_eq!(ownership.shared_family("other").unwrap(), ["other", "child"]);
        // Accounts that are alone or not configured share with nobody.
        assert_eq!(ownership.shared_family("single"), None);
        assert_eq!(ownership.shared_family("outside"), None);
        assert_eq!(ownership, Ownership::parse("home work lab\nother child\nsingle").unwrap());
    }

    #[test]
    fn python_line_boundaries_and_separators_are_recognized() {
        for boundary in [
            "\n", "\r\n", "\r", "\u{b}", "\u{c}", "\u{1c}", "\u{1e}", "\u{85}", "\u{2028}",
        ] {
            let ownership = Ownership::parse(&format!("home work{boundary}other child")).unwrap();
            assert_eq!(ownership.families().len(), 2, "{boundary:?}");
        }
        for space in ["\t", " ", "\u{1f}", "\u{a0}", "\u{1680}", "\u{2007}", "\u{3000}"] {
            let ownership = Ownership::parse(&format!("home{space}work")).unwrap();
            assert_eq!(ownership.shared_family("work").unwrap(), ["home", "work"], "{space:?}");
        }
    }

    #[test]
    fn ambiguous_unsafe_and_unbounded_configuration_is_refused() {
        for text in [
            "home home",
            "home work\nother work",
            "home ../work",
            "home -option",
            "home 1work",
            "home work$$",
            "home тест",
            "\u{feff}home work",
            "home work\n#\0",
        ] {
            assert!(Ownership::parse(text).is_err(), "{text:?}");
        }
        assert!(Ownership::parse(&"#".repeat(MAX_BYTES)).is_ok());
        assert!(Ownership::parse(&"#".repeat(MAX_BYTES + 1)).is_err());
        assert!(is_account_name(&"a".repeat(32)) && !is_account_name(&"a".repeat(33)));
        assert!(is_account_name("machine$") && !is_account_name("$") && !is_account_name(""));
    }
}
