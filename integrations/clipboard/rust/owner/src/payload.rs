// SPDX-License-Identifier: GPL-3.0-or-later
//! The clipboard value and the formats offered for it.

use std::ffi::OsStr;
use std::io::{self, Read};
use std::rc::Rc;

const TEXT: &str = "text/plain;charset=utf-8";
const FILES: &str = "text/uri-list";
const GNOME_FILES: &str = "x-special/gnome-copied-files";
const PNG: &str = "image/png";
const PNG_SIGNATURE: &[u8] = b"\x89PNG\r\n\x1a\n";

/// Contents shared by every transfer of the same format.
pub type Bytes = Rc<Vec<u8>>;

/// The values the bridge can publish.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Text,
    Files,
    Png,
}

impl Kind {
    pub fn from_mime(mime: &OsStr) -> Option<Self> {
        match mime.to_str()? {
            TEXT => Some(Self::Text),
            FILES => Some(Self::Files),
            PNG => Some(Self::Png),
            _ => None,
        }
    }

    /// The largest accepted value in bytes.
    fn limit(self) -> usize {
        match self {
            Self::Text | Self::Files => 1 << 20,
            Self::Png => 32 << 20,
        }
    }
}

pub struct Payload {
    kind: Kind,
    data: Vec<u8>,
}

impl Payload {
    /// Read one value to its end. `None` means it is too large or not a PNG.
    pub fn read(kind: Kind, input: impl Read) -> io::Result<Option<Self>> {
        let limit = kind.limit();
        let mut data = Vec::new();
        input.take(limit as u64 + 1).read_to_end(&mut data)?;
        if data.len() > limit || (kind == Kind::Png && !data.starts_with(PNG_SIGNATURE)) {
            return Ok(None);
        }
        Ok(Some(Self { kind, data }))
    }

    /// Target names with their contents, in the order TARGETS lists them.
    pub fn into_formats(self) -> Vec<(&'static str, Bytes)> {
        let original = Rc::new(self.data);
        match self.kind {
            Kind::Text => vec![
                ("UTF8_STRING", Rc::clone(&original)),
                (TEXT, Rc::clone(&original)),
                ("text/plain", Rc::clone(&original)),
                ("STRING", Rc::new(latin1(&original))),
            ],
            Kind::Files => vec![
                (FILES, Rc::clone(&original)),
                (GNOME_FILES, Rc::new(gnome_copied_files(&original))),
            ],
            Kind::Png => vec![(PNG, original)],
        }
    }
}

/// STRING is Latin-1. Invalid UTF-8 and characters outside it become `?`.
fn latin1(text: &[u8]) -> Vec<u8> {
    String::from_utf8_lossy(text)
        .chars()
        .map(|character| u8::try_from(character).unwrap_or(b'?'))
        .collect()
}

/// The file managers' list: an action and one URL per line, with no final
/// newline. The bridge has already turned a cut into a copy.
fn gnome_copied_files(uris: &[u8]) -> Vec<u8> {
    let mut list = b"copy\n".to_vec();
    list.extend(split_lines(uris).join(&b'\n'));
    list
}

/// Lines ended by LF, CR or CRLF, like Python's `bytes.splitlines()`.
fn split_lines(data: &[u8]) -> Vec<&[u8]> {
    let mut lines = Vec::new();
    let mut rest = data;
    while !rest.is_empty() {
        let end = rest
            .iter()
            .position(|byte| matches!(byte, b'\n' | b'\r'))
            .unwrap_or(rest.len());
        lines.push(&rest[..end]);
        let crlf = rest[end..].starts_with(b"\r\n");
        let next = end + 1 + usize::from(crlf);
        rest = rest.get(next..).unwrap_or_default();
    }
    lines
}

#[cfg(test)]
mod tests {
    use super::*;

    fn accepts(kind: Kind, value: &[u8]) -> bool {
        Payload::read(kind, value).unwrap().is_some()
    }

    fn formats(kind: Kind, value: &[u8]) -> Vec<(&'static str, Vec<u8>)> {
        let payload = Payload::read(kind, value).unwrap().expect("accepted");
        let formats = payload.into_formats().into_iter();
        formats.map(|(name, data)| (name, data.to_vec())).collect()
    }

    #[test]
    fn only_the_three_bridge_types_are_known() {
        let kind = |mime: &str| Kind::from_mime(OsStr::new(mime));
        assert_eq!(kind("text/plain;charset=utf-8"), Some(Kind::Text));
        assert_eq!(kind("text/uri-list"), Some(Kind::Files));
        assert_eq!(kind("image/png"), Some(Kind::Png));
        for unknown in ["", "text/plain", "IMAGE/PNG", "image/png ", "image/jpeg"] {
            assert_eq!(kind(unknown), None);
        }
    }

    #[test]
    fn text_and_file_lists_stop_at_one_mebibyte() {
        for kind in [Kind::Text, Kind::Files] {
            let mut value = vec![b'x'; 1 << 20];
            assert!(accepts(kind, &value));
            value.push(b'x');
            assert!(!accepts(kind, &value));
        }
    }

    #[test]
    fn images_need_a_signature_and_stop_at_32_mebibytes() {
        assert!(!accepts(Kind::Png, b""));
        assert!(!accepts(Kind::Png, b"\x89PNG\r\n"));
        assert!(!accepts(Kind::Png, b"plain text"));
        assert!(accepts(Kind::Png, PNG_SIGNATURE));

        let mut value = PNG_SIGNATURE.to_vec();
        value.resize(32 << 20, 0);
        assert!(accepts(Kind::Png, &value));
        value.push(0);
        assert!(!accepts(Kind::Png, &value));
    }

    #[test]
    fn text_is_offered_unchanged_except_as_string() {
        let text = "Größe Т\n".as_bytes();
        assert_eq!(
            formats(Kind::Text, text),
            [
                ("UTF8_STRING", text.to_vec()),
                ("text/plain;charset=utf-8", text.to_vec()),
                ("text/plain", text.to_vec()),
                ("STRING", b"Gr\xf6\xdfe ?\n".to_vec()),
            ]
        );
    }

    #[test]
    fn empty_text_is_a_value() {
        assert!(formats(Kind::Text, b"")
            .iter()
            .all(|(_, data)| data.is_empty()));
    }

    #[test]
    fn string_replaces_each_invalid_sequence_once() {
        // Counts match Python's decode(errors='replace').
        assert_eq!(latin1(b"\x00a\x7f"), b"\x00a\x7f");
        assert_eq!(latin1(b"\xff"), b"?");
        assert_eq!(latin1(b"\xe2\x82"), b"?");
        assert_eq!(latin1(b"\xe2\x82A"), b"?A");
        assert_eq!(latin1(b"\xf0\x90\x80A"), b"?A");
        assert_eq!(latin1(b"\xc0\x80"), b"??");
        assert_eq!(latin1(b"\xed\xa0\x80"), b"???");
    }

    #[test]
    fn files_are_offered_as_urls_and_as_a_gnome_copy() {
        let uris = b"file:///tmp/a%20b.zip\r\nfile:///tmp/folder\r\n";
        assert_eq!(
            formats(Kind::Files, uris),
            [
                ("text/uri-list", uris.to_vec()),
                (
                    "x-special/gnome-copied-files",
                    b"copy\nfile:///tmp/a%20b.zip\nfile:///tmp/folder".to_vec()
                ),
            ]
        );
        assert_eq!(gnome_copied_files(b""), b"copy\n");
    }

    #[test]
    fn images_are_offered_only_as_png() {
        let image = [PNG_SIGNATURE, b"\x00\xff"].concat();
        assert_eq!(formats(Kind::Png, &image), [("image/png", image)]);
    }

    #[test]
    fn lines_split_like_python() {
        let none: [&[u8]; 0] = [];
        assert_eq!(split_lines(b""), none);
        assert_eq!(split_lines(b"\n"), [b""]);
        assert_eq!(split_lines(b"a"), [b"a"]);
        assert_eq!(split_lines(b"a\r\nb\rc\nd"), [b"a", b"b", b"c", b"d"]);
        assert_eq!(split_lines(b"a\n\r\nb\n"), [&b"a"[..], b"", b"b"]);
    }
}
