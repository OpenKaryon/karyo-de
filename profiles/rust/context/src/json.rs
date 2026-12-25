// SPDX-License-Identifier: GPL-3.0-or-later
//! JSON as Python's `json` module reads and writes it.
//!
//! That module accepts documents that strict parsers refuse. A later member replaces an earlier one
//! of the same name whatever its value was, and values include `NaN`, numbers beyond every range
//! and strings with half of a surrogate pair. Reading exactly this language keeps a file valid or
//! invalid for this command and the Python profile tools alike.
use crate::error::{Error, Result};
use crate::text::MAX_INTEGER_DIGITS;
use std::collections::HashMap;

/// Nested lists and objects in one member. CPython 3.13 gives up at about the same depth.
const MAX_DEPTH: usize = 10_000;

const SYNTAX: Error = Error::Invalid("Invalid JSON document");

/// Reads a document that is one object. The last member of a name counts.
///
/// No caller accepts anything but text. `None` stands for a value of another type and for a string
/// that is not valid Unicode.
pub fn object(document: &str) -> Result<HashMap<String, Option<String>>> {
    let mut reader = Reader { rest: document };
    let mut members = HashMap::new();
    reader.skip_space();
    reader.expect("{")?;
    let mut more = reader.first_item("}");
    while more {
        // Python keeps a name that is not valid Unicode, but no caller could accept it.
        let name = reader.name()?.ok_or(SYNTAX)?;
        members.insert(name, reader.value()?);
        more = reader.next_item("}")?;
    }
    reader.skip_space();
    if !reader.rest.is_empty() {
        return Err(SYNTAX);
    }
    Ok(members)
}

/// A string literal like that of `json.dumps`, which escapes all but printable ASCII.
pub fn quote(text: &str) -> String {
    let mut literal = String::from('"');
    for c in text.chars() {
        match c {
            '"' => literal.push_str(r#"\""#),
            '\\' => literal.push_str(r"\\"),
            '\n' => literal.push_str(r"\n"),
            '\r' => literal.push_str(r"\r"),
            '\t' => literal.push_str(r"\t"),
            '\u{8}' => literal.push_str(r"\b"),
            '\u{c}' => literal.push_str(r"\f"),
            ' '..='~' => literal.push(c),
            _ => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    literal.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    literal.push('"');
    literal
}

/// The part of a document that is still to be read.
struct Reader<'a> {
    rest: &'a str,
}

impl Reader<'_> {
    fn skip_space(&mut self) {
        self.rest = self.rest.trim_start_matches([' ', '\t', '\n', '\r']);
    }

    /// Reads a token if it comes next.
    fn take(&mut self, token: &str) -> bool {
        let rest = self.rest.strip_prefix(token);
        self.rest = rest.unwrap_or(self.rest);
        rest.is_some()
    }

    fn expect(&mut self, token: &str) -> Result<()> {
        if !self.take(token) {
            return Err(SYNTAX);
        }
        Ok(())
    }

    fn character(&mut self) -> Result<char> {
        let mut characters = self.rest.chars();
        let c = characters.next().ok_or(SYNTAX)?;
        self.rest = characters.as_str();
        Ok(c)
    }

    /// Moves to the first item after an opening bracket, if there is one.
    fn first_item(&mut self, close: &str) -> bool {
        self.skip_space();
        !self.take(close)
    }

    /// Moves to the next item after a complete one, if there is one.
    fn next_item(&mut self, close: &str) -> Result<bool> {
        self.skip_space();
        if self.take(close) {
            return Ok(false);
        }
        self.expect(",")?;
        self.skip_space();
        Ok(true)
    }

    /// Reads the name of a member and moves to its value.
    fn name(&mut self) -> Result<Option<String>> {
        let name = self.string()?;
        self.skip_space();
        self.expect(":")?;
        self.skip_space();
        Ok(name)
    }

    fn value(&mut self) -> Result<Option<String>> {
        if self.rest.starts_with('"') {
            return self.string();
        }
        self.skip_value()?;
        Ok(None)
    }

    /// Checks a value without keeping it. Input decides the depth, so nothing here recurses.
    fn skip_value(&mut self) -> Result<()> {
        // The brackets that close the lists and objects around the current position.
        let mut open: Vec<&str> = Vec::new();
        loop {
            if open.last() == Some(&"}") {
                self.name()?;
            }
            if let Some(close) = self.open_bracket() {
                if open.len() == MAX_DEPTH {
                    return Err(Error::Invalid("JSON document is nested too deeply"));
                }
                if self.first_item(close) {
                    open.push(close);
                    continue;
                }
            } else {
                self.scalar()?;
            }
            // One value is complete, and every list or object that ends with it is complete too.
            while let Some(close) = open.last() {
                if self.next_item(close)? {
                    break;
                }
                open.pop();
            }
            if open.is_empty() {
                return Ok(());
            }
        }
    }

    /// Reads the start of a list or an object and returns the bracket that closes it.
    fn open_bracket(&mut self) -> Option<&'static str> {
        if self.take("[") {
            Some("]")
        } else if self.take("{") {
            Some("}")
        } else {
            None
        }
    }

    fn scalar(&mut self) -> Result<()> {
        if self.rest.starts_with('"') {
            self.string()?;
            return Ok(());
        }
        let constants = ["null", "true", "false", "NaN", "Infinity", "-Infinity"];
        if constants.into_iter().any(|constant| self.take(constant)) {
            return Ok(());
        }
        self.number()
    }

    fn number(&mut self) -> Result<()> {
        self.take("-");
        let digits = if self.take("0") { 1 } else { self.digits()? };
        let fraction = self.take(".");
        if fraction {
            self.digits()?;
        }
        let exponent = self.take("e") || self.take("E");
        if exponent {
            let _sign = self.take("+") || self.take("-");
            self.digits()?;
        }
        // With a fraction or an exponent it is a float, whose length Python does not limit.
        if digits > MAX_INTEGER_DIGITS && !fraction && !exponent {
            return Err(Error::Invalid("JSON document has an oversized integer"));
        }
        Ok(())
    }

    /// Reads at least one digit and counts them.
    fn digits(&mut self) -> Result<usize> {
        let rest = self.rest.trim_start_matches(|c: char| c.is_ascii_digit());
        let count = self.rest.len() - rest.len();
        if count == 0 {
            return Err(SYNTAX);
        }
        self.rest = rest;
        Ok(count)
    }

    /// Reads a string literal. The result is `None` if it holds half of a surrogate pair.
    fn string(&mut self) -> Result<Option<String>> {
        self.expect("\"")?;
        // Escapes stand for units of UTF-16, and only two of them in a row can form a pair.
        let mut units: Vec<u16> = Vec::new();
        loop {
            match self.character()? {
                '"' => return Ok(String::from_utf16(&units).ok()),
                '\\' => units.push(self.escape()?),
                '\0'..='\u{1f}' => return Err(SYNTAX),
                c => units.extend_from_slice(c.encode_utf16(&mut [0; 2])),
            }
        }
    }

    /// Reads the part of an escape sequence after its backslash.
    fn escape(&mut self) -> Result<u16> {
        let c = match self.character()? {
            c @ ('"' | '\\' | '/') => c,
            'b' => '\u{8}',
            'f' => '\u{c}',
            'n' => '\n',
            'r' => '\r',
            't' => '\t',
            'u' => return self.code_unit(),
            _ => return Err(SYNTAX),
        };
        Ok(c as u16)
    }

    /// Reads the four digits of a `\u` escape.
    fn code_unit(&mut self) -> Result<u16> {
        let mut unit = 0;
        for _ in 0..4 {
            let digit = self.character()?.to_digit(16).ok_or(SYNTAX)?;
            unit = unit * 16 + digit as u16;
        }
        Ok(unit)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The value of the member `a`, which the document must have.
    fn member(document: &str) -> Option<String> {
        object(document).unwrap().remove("a").unwrap()
    }

    fn text(value: &str) -> Option<String> {
        Some(value.into())
    }

    #[test]
    fn the_last_member_of_a_name_replaces_any_value() {
        assert!(object("\t{ }\r\n").unwrap().is_empty());
        assert_eq!(member(r#" { "a" : 1 , "b" : 2 , "a" : "x" } "#), text("x"));
        assert_eq!(member(r#"{"a": "x", "a": null}"#), None);
        assert_eq!(member(r#"{"\u0061": "x"}"#), text("x"));
    }

    #[test]
    fn values_that_strict_parsers_refuse_are_read() {
        let values = "null true false NaN Infinity -Infinity 0 -0 12.50 1e999 -1E-7 2E+3 \
                      [] {} [[],[{}]] [1,\"]\"] {\"b\":[{\"c\":\"}\"},2]} \"\\ud800\"";
        for value in values.split(' ') {
            let document = format!(r#"{{"a": {value}, "a": "x"}}"#);
            assert_eq!(member(&document), text("x"), "{document}");
        }
    }

    #[test]
    fn malformed_values_are_errors_even_if_a_later_member_replaces_them() {
        let values = "nul nan -NaN +1 01 1. .5 1e 1e+ 1e+-1 - 0x1 ' '' [ ] { } [1,] [,1] [1;2] \
                      [1 {1:2} {\"b\"} {\"b\":} {\"b\":1,} {\"b\":1] [} {] [[] \
                      \"\\x\" \"\\u12\" \"\\u12g4\" \"\\u+123\" \"\\ud83e\\u12\"";
        let others = ["", "\"\t\"", "\"\n\"", "\"", "\"\\"];
        for value in values.split(' ').chain(others) {
            let document = format!(r#"{{"a": {value}, "a": "x"}}"#);
            assert!(object(&document).is_err(), "{document}");
        }
    }

    #[test]
    fn only_one_complete_object_is_a_document() {
        for document in ["", " ", "[]", "\"a\"", "{", "{}{}", "{} x", "\u{feff}{}"] {
            assert!(object(document).is_err(), "{document:?}");
        }
        for document in [r#"{"a"}"#, r#"{"a":1,}"#, "{,}", "{a:1}", "{\u{c}}"] {
            assert!(object(document).is_err(), "{document:?}");
        }
    }

    #[test]
    fn escapes_join_only_complete_surrogate_pairs() {
        let escaped = r#"{"a": "\"\\\/\b\f\n\r\t\u0416\uD83E\uDdEa"}"#;
        assert_eq!(member(escaped), text("\"\\/\u{8}\u{c}\n\r\tЖ🧪"));
        for half in [r"\ud83e", r"\uddea", r"\ud83e\n", r"\ud83e\ud83e\uddea"] {
            let document = format!(r#"{{"a": "{half}"}}"#);
            assert_eq!(member(&document), None, "{document}");
        }
        assert!(object(r#"{"\uddea": 1}"#).is_err());
    }

    #[test]
    fn integers_are_bounded_but_floats_are_not() {
        let accepts = |template: &str| {
            let value = template.replace('N', &"9".repeat(4300));
            object(&format!(r#"{{"a": {value}}}"#)).is_ok()
        };
        assert!(accepts("N") && accepts("-N") && accepts("1N.0") && accepts("1Ne1"));
        assert!(!accepts("1N") && !accepts("-1N"));
    }

    #[test]
    fn nesting_is_bounded() {
        let nested = |depth| format!(r#"{{"a": {}{}}}"#, "[".repeat(depth), "]".repeat(depth));
        assert!(object(&nested(MAX_DEPTH)).is_ok());
        assert!(object(&nested(MAX_DEPTH + 1)).is_err());
        assert!(object(&"{\"a\":".repeat(100_000)).is_err());
    }

    #[test]
    fn literals_are_printable_ascii() {
        assert_eq!(quote("/home/work"), r#""/home/work""#);
        assert_eq!(quote("\"\\\n\r\t\u{8}\u{c}/~"), r#""\"\\\n\r\t\b\f/~""#);
        assert_eq!(
            quote("\0\u{1f}\u{7f}é\u{2028}🧪"),
            r#""\u0000\u001f\u007f\u00e9\u2028\ud83e\uddea""#
        );
    }
}
