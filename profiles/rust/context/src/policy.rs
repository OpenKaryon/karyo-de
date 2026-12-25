// SPDX-License-Identifier: GPL-3.0-or-later
//! Rules for account names and labels, whichever file they come from.
use crate::error::{Error, Result};
use crate::{text, unicode};

const MAX_ACCOUNT_NAME_BYTES: usize = 32;
const MAX_LABEL_CHARACTERS: usize = 80;

/// Accepts `[A-Za-z_][A-Za-z0-9_.-]*\$?` up to its maximum length.
pub fn check_account_name(name: &str) -> Result<()> {
    let body = name.strip_suffix('$').unwrap_or(name);
    let valid = name.len() <= MAX_ACCOUNT_NAME_BYTES
        && body.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && body
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-'));
    if !valid {
        return Err(Error::Invalid("Invalid local desktop account name"));
    }
    Ok(())
}

/// Accepts text that is safe to show and to store in a GECOS field, without the space around it.
pub fn label(value: &str) -> Result<&str> {
    // Checked before stripping, which would hide separators that must not appear at all.
    if !value.chars().all(unicode::is_visible) {
        return Err(Error::Invalid("Desktop label must not contain control characters"));
    }
    let value = text::strip(value);
    if value.is_empty()
        || value.chars().count() > MAX_LABEL_CHARACTERS
        || value.contains([':', ','])
    {
        return Err(Error::Invalid("Desktop label must be a single safe GECOS name"));
    }
    Ok(value)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn account_names_are_bounded_ascii_identifiers() {
        for name in ["main", "_", "a.b-c_1", "machine$", &"a".repeat(32)] {
            assert!(check_account_name(name).is_ok(), "{name}");
        }
        let too_long = "a".repeat(33);
        let refused = [
            "", "$", "a$$", "a$b", "1a", "-option", ".a", "a b", "a/b", "a:b", "root\n", "тест",
            "../user", &too_long,
        ];
        for name in refused {
            assert!(check_account_name(name).is_err(), "{name:?}");
        }
    }

    #[test]
    fn labels_keep_inner_space_and_lose_outer_space() {
        assert_eq!(label("  Среда\u{a0}№ 1 \u{3000}").unwrap(), "Среда\u{a0}№ 1");
        assert_eq!(label("R & D").unwrap(), "R & D");
    }

    #[test]
    fn unsafe_and_empty_labels_are_refused() {
        let refused = [
            "",
            " \u{a0} ",
            "two\nlines",
            "\tindented",
            "x:y",
            "x,y",
            "\u{202e}Spoof",
            "x\u{2028}",
        ];
        for value in refused {
            assert!(label(value).is_err(), "{value:?}");
        }
    }

    #[test]
    fn label_length_counts_characters_without_outer_space() {
        let longest = "🧪".repeat(80);
        assert_eq!(label(&format!(" {longest} ")).unwrap(), longest);
        assert!(label(&"a".repeat(81)).is_err());
    }
}
