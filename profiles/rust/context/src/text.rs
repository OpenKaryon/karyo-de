// SPDX-License-Identifier: GPL-3.0-or-later
//! String operations with the results of their Python counterparts.
//!
//! Python counts the separators U+001C to U+001F as white space and ends lines at more characters
//! than the standard library does. Metadata has to mean the same here and in the profile tools.

/// The longest number that `int()` converts, which bounds its quadratic algorithm.
pub const MAX_INTEGER_DIGITS: usize = 4300;

/// Whether `str.isspace()` holds for a character.
pub fn is_space(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

/// Whether `str.splitlines()` ends a line at a character.
pub fn is_line_break(c: char) -> bool {
    matches!(c, '\n'..='\r' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}')
}

/// Removes the white space around a value, like `str.strip()`.
pub fn strip(value: &str) -> &str {
    value.trim_matches(is_space)
}

/// The words between white space, like `str.split()`.
pub fn words(value: &str) -> impl Iterator<Item = &str> {
    value.split(is_space).filter(|word| !word.is_empty())
}

/// The lines of `str.splitlines()`, with additional empty ones in CRLF and after a final break.
pub fn lines(value: &str) -> impl Iterator<Item = &str> {
    value.split(is_line_break)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn joined<'a>(parts: impl Iterator<Item = &'a str>) -> String {
        parts.collect::<Vec<_>>().join("|")
    }

    #[test]
    fn information_separators_are_white_space() {
        assert_eq!(strip("\u{1c}\t a\u{1f}b \u{a0}\u{3000}\u{1f}"), "a\u{1f}b");
        assert_eq!(joined(words(" a\u{1f}b\u{2003}\u{85}c ")), "a|b|c");
        assert_eq!(words(" \u{1f}\n").count(), 0);
    }

    #[test]
    fn lines_end_at_every_python_boundary() {
        let text = "a\nb\u{b}c\u{c}d\re\u{1c}f\u{1d}g\u{1e}h\u{85}i\u{2028}j\u{2029}k\u{1f}k\tk";
        assert_eq!(joined(lines(text)), "a|b|c|d|e|f|g|h|i|j|k\u{1f}k\tk");
        assert_eq!(joined(lines("a\r\nb\n")), "a||b|");
    }

    #[test]
    fn zero_width_characters_are_no_white_space() {
        for c in ['\u{180e}', '\u{200b}', '\u{2060}', '\u{feff}'] {
            assert!(!is_space(c) && !is_line_break(c), "{c:?}");
        }
    }
}
