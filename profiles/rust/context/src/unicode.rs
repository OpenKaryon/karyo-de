// SPDX-License-Identifier: GPL-3.0-or-later
//! Character classes in the Unicode version of the Python profile tools.
//!
//! `Age` pins Unicode 15.1, which Python 3.13 in Debian 13 implements. A newer table alone would
//! accept characters that these tools still refuse as unassigned.
use regex_syntax::hir::{Class, ClassUnicode, ClassUnicodeRange, Hir, HirKind};
use std::sync::LazyLock;

static VISIBLE: LazyLock<ClassUnicode> =
    LazyLock::new(|| class(r"[\p{Age=15.1}--[\p{Cc}\p{Cf}\p{Cn}\p{Co}\p{Zl}\p{Zp}]]"));

static DECIMAL: LazyLock<ClassUnicode> = LazyLock::new(|| class(r"[\p{Age=15.1}&&\p{Nd}]"));

/// Resolves a constant pattern. It fails only for a table without the class, never for input.
fn class(pattern: &str) -> ClassUnicode {
    match regex_syntax::parse(pattern).map(Hir::into_kind) {
        Ok(HirKind::Class(Class::Unicode(class))) => class,
        other => panic!("{pattern} is not a character class: {other:?}"),
    }
}

/// The range of a class that holds a character. The ranges are sorted and do not overlap.
fn find(class: &ClassUnicode, c: char) -> Option<&ClassUnicodeRange> {
    let ranges = class.ranges();
    let candidate = ranges.partition_point(|range| range.end() < c);
    ranges.get(candidate).filter(|range| range.start() <= c)
}

/// Whether a label may hold a character: no control, format, private or unassigned code point
/// and no line or paragraph separator.
pub fn is_visible(c: char) -> bool {
    // Metadata in ASCII, the most common kind, does not have to resolve a class.
    if c.is_ascii() {
        return !c.is_ascii_control();
    }
    find(&VISIBLE, c).is_some()
}

/// The value of a character that `str.isdecimal()` accepts.
pub fn decimal_digit(c: char) -> Option<u32> {
    if c.is_ascii() {
        return c.to_digit(10);
    }
    // Unicode encodes the digits of every script in a row from zero to nine. A range holds one
    // such row or several.
    let digits = find(&DECIMAL, c)?;
    Some((u32::from(c) - u32::from(digits.start())) % 10)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn letters_marks_symbols_and_spaces_are_visible() {
        // The last character is among the few that version 15.1 added.
        for c in " ~éЖ\u{301}\u{a0}\u{3000}漢🧪\u{2ffc}".chars() {
            assert!(is_visible(c), "{c:?}");
        }
    }

    #[test]
    fn invisible_private_and_unassigned_code_points_are_refused() {
        let controls = "\0\t\n\u{1f}\u{7f}\u{85}\u{2028}\u{2029}";
        let formats = "\u{ad}\u{200b}\u{200d}\u{202e}\u{feff}\u{e0001}";
        let others = "\u{378}\u{e000}\u{ffff}\u{10ffff}";
        for c in [controls, formats, others].concat().chars() {
            assert!(!is_visible(c), "{c:?}");
        }
    }

    #[test]
    fn characters_after_the_pinned_version_are_unassigned() {
        // The Garay script joined Unicode in version 16.
        assert!(!is_visible('\u{10d50}'));
        assert_eq!(decimal_digit('\u{10d40}'), None);
    }

    #[test]
    fn digits_of_every_script_have_their_value() {
        // The mathematical digits are five rows in one range.
        for (zero, count) in [('0', 10), ('\u{660}', 10), ('\u{1d7ce}', 50)] {
            for offset in 0..count {
                let digit = char::from_u32(u32::from(zero) + offset).unwrap();
                assert_eq!(decimal_digit(digit), Some(offset % 10), "{digit:?}");
            }
        }
        for c in "a-+²½一Ⅷ".chars() {
            assert_eq!(decimal_digit(c), None, "{c:?}");
        }
    }
}
