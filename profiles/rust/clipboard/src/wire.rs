// SPDX-License-Identifier: GPL-3.0-or-later
//! The wire protocol shared with `karyo_profiles.clipboard`.
//!
//! A frame is a big-endian `u32` size followed by that many bytes. Requests and
//! replies both start with version 1, one operation byte and a 32-byte revision.
//! A selection is `MIME type, NUL, bytes`. The bytes stay opaque: the broker neither
//! decodes text nor parses images.
use std::fmt;
use std::io::Read;
use std::sync::Arc;

use sha2::{Digest, Sha256};

use crate::error::{Error, Result};

/// Largest selection, not counting its MIME type.
pub const LIMIT: usize = 8 * 1024 * 1024;
/// Largest accepted frame, with room for the header and a MIME type.
pub const FRAME_LIMIT: usize = LIMIT + 128;
/// Version, operation and revision.
pub const HEADER: usize = 34;

const PREFIX: usize = 4;
const VERSION: u8 = 1;
const TYPES: [&[u8]; 2] = [b"text/plain;charset=utf-8", b"image/png"];

pub type Revision = [u8; 32];
pub const ZERO: Revision = [0; 32];

/// Read one frame without its size prefix.
pub fn read_frame(mut reader: impl Read) -> Result<Vec<u8>> {
    let mut prefix = [0; PREFIX];
    reader.read_exact(&mut prefix)?;
    let size = u32::from_be_bytes(prefix) as usize;
    if !(HEADER..=FRAME_LIMIT).contains(&size) {
        return Err(Error::Invalid("Unsupported clipboard frame size"));
    }
    let mut frame = Vec::with_capacity(size);
    reader.take(size as u64).read_to_end(&mut frame)?;
    if frame.len() != size {
        return Err(Error::Invalid("Incomplete clipboard frame"));
    }
    Ok(frame)
}

/// A validated selection. Clones share one allocation.
#[derive(Clone, Eq, PartialEq)]
pub struct Selection(Arc<Vec<u8>>);

impl Selection {
    fn parse(value: Vec<u8>) -> Result<Self> {
        let mut parts = value.splitn(2, |byte| *byte == 0);
        match (parts.next(), parts.next()) {
            (Some(mime), Some(data)) if TYPES.contains(&mime) && data.len() <= LIMIT => {}
            _ => return Err(Error::Invalid("Unsupported clipboard content")),
        }
        Ok(Self(Arc::new(value)))
    }

    /// The MIME type, its separator and the content.
    pub fn as_bytes(&self) -> &[u8] {
        &self.0
    }

    pub fn revision(&self) -> Revision {
        digest(b'D', self.as_bytes())
    }
}

/// Selections can be secrets, so diagnostics only ever show their size.
impl fmt::Debug for Selection {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "Selection({} bytes)", self.0.len())
    }
}

/// The revision of an explicitly cleared selection.
pub fn cleared_revision() -> Revision {
    digest(b'C', &[])
}

fn digest(kind: u8, value: &[u8]) -> Revision {
    let mut hasher = Sha256::new();
    hasher.update([kind]);
    hasher.update(value);
    hasher.finalize().into()
}

#[derive(Debug, Eq, PartialEq)]
pub enum Operation {
    /// `G`: report the current selection.
    Get,
    /// `U`: replace the current selection.
    Update(Selection),
    /// `S`: publish only if the family has no state yet.
    Seed(Selection),
    /// `C`: record an explicit clear.
    Clear,
}

#[derive(Debug, Eq, PartialEq)]
pub struct Request {
    /// The revision that the client already has.
    pub known: Revision,
    pub operation: Operation,
}

impl Request {
    pub fn parse(mut frame: Vec<u8>) -> Result<Self> {
        if frame.len() < HEADER || frame[0] != VERSION {
            return Err(Error::Invalid("Unsupported clipboard request"));
        }
        let kind = frame[1];
        let mut known = ZERO;
        known.copy_from_slice(&frame[2..HEADER]);
        // Shift in place: a large selection is never copied to a second buffer.
        frame.drain(..HEADER);
        let operation = match kind {
            b'U' => Operation::Update(Selection::parse(frame)?),
            b'S' => Operation::Seed(Selection::parse(frame)?),
            b'G' if frame.is_empty() => Operation::Get,
            b'C' if frame.is_empty() => Operation::Clear,
            _ => return Err(Error::Invalid("Unsupported clipboard request")),
        };
        Ok(Self { known, operation })
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum Response {
    /// `E`: the peer does not belong to a shared family.
    Excluded,
    /// `Z`: the family has no state since the cache was last reset.
    Empty,
    /// `N`: the revision known to the client is still current.
    Unchanged(Revision),
    /// `C`: the family selection was cleared explicitly.
    Cleared(Revision),
    /// `D`: the current selection.
    Data(Revision, Selection),
}

impl Response {
    /// The size prefix and header. [`Response::body`] completes the frame, so a
    /// large selection goes from the cache to the socket without a copy.
    pub fn head(&self) -> [u8; PREFIX + HEADER] {
        let (kind, revision) = match self {
            Response::Excluded => (b'E', &ZERO),
            Response::Empty => (b'Z', &ZERO),
            Response::Unchanged(revision) => (b'N', revision),
            Response::Cleared(revision) => (b'C', revision),
            Response::Data(revision, _) => (b'D', revision),
        };
        let size = HEADER + self.body().len();
        let mut head = [0; PREFIX + HEADER];
        head[..PREFIX].copy_from_slice(&(size as u32).to_be_bytes());
        head[PREFIX] = VERSION;
        head[PREFIX + 1] = kind;
        head[PREFIX + 2..].copy_from_slice(revision);
        head
    }

    pub fn body(&self) -> &[u8] {
        match self {
            Response::Data(_, selection) => selection.as_bytes(),
            _ => &[],
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frame(operation: u8, value: &[u8]) -> Vec<u8> {
        let mut frame = vec![VERSION, operation];
        frame.extend_from_slice(&[7; 32]);
        frame.extend_from_slice(value);
        frame
    }

    fn sized(size: usize, body: &[u8]) -> Vec<u8> {
        let mut stream = (size as u32).to_be_bytes().to_vec();
        stream.extend_from_slice(body);
        stream
    }

    #[test]
    fn frames_are_bounded_and_complete() {
        for size in [0, HEADER - 1, FRAME_LIMIT + 1, u32::MAX as usize] {
            assert!(read_frame(&sized(size, &[1; 64])[..]).is_err(), "{size}");
        }
        assert!(read_frame(&[0u8; 3][..]).is_err());
        assert!(read_frame(&sized(HEADER, &[1; HEADER - 1])[..]).is_err());
        // Bytes after the announced size belong to nobody and stay unread.
        let stream = sized(HEADER, &[1; HEADER + 5]);
        let mut reader = &stream[..];
        assert_eq!(read_frame(&mut reader).unwrap(), [1; HEADER]);
        assert_eq!(reader.len(), 5);
    }

    #[test]
    fn requests_keep_the_known_revision_and_exact_binary_content() {
        let png = b"image/png\0\x89PNG\r\n\x1a\n\0\xff\0";
        let request = Request::parse(frame(b'U', png)).unwrap();
        assert_eq!(request.known, [7; 32]);
        let Operation::Update(selection) = request.operation else {
            panic!("not an update");
        };
        assert_eq!(selection.as_bytes(), png);
        assert_eq!(Request::parse(frame(b'G', b"")).unwrap().operation, Operation::Get);
        assert_eq!(Request::parse(frame(b'C', b"")).unwrap().operation, Operation::Clear);
        // Empty text is a selection, not a missing one.
        assert!(Request::parse(frame(b'S', b"text/plain;charset=utf-8\0")).is_ok());
    }

    #[test]
    fn malformed_requests_are_refused() {
        let mut version = frame(b'G', b"");
        version[0] = 2;
        for request in [
            vec![],
            vec![VERSION; HEADER - 1],
            version,
            frame(b'X', b""),
            frame(b'G', b"uid=1001"),
            frame(b'C', b"\0"),
            frame(b'U', b""),
            frame(b'U', b"image/png"),
            frame(b'S', b"text/html\0<b>"),
            frame(b'U', b"text/plain\0legacy"),
            frame(b'U', b"IMAGE/PNG\0"),
        ] {
            assert!(Request::parse(request).is_err());
        }
    }

    #[test]
    fn the_content_limit_excludes_the_mime_type() {
        for (size, accepted) in [(LIMIT, true), (LIMIT + 1, false)] {
            let mut value = b"text/plain;charset=utf-8\0".to_vec();
            value.resize(value.len() + size, 0);
            assert_eq!(Request::parse(frame(b'U', &value)).is_ok(), accepted);
        }
    }

    #[test]
    fn replies_have_the_fixed_layout() {
        let excluded = Response::Excluded.head();
        assert_eq!(excluded[..6], [0, 0, 0, 34, 1, b'E']);
        assert_eq!(excluded[6..], ZERO);
        assert_eq!(Response::Empty.head()[5], b'Z');
        assert_eq!(Response::Unchanged([9; 32]).head()[5..7], [b'N', 9]);
        assert_eq!(Response::Cleared(cleared_revision()).head()[5], b'C');

        let selection = Selection::parse(b"image/png\0bytes".to_vec()).unwrap();
        let data = Response::Data(selection.revision(), selection.clone());
        assert_eq!(data.head()[..6], [0, 0, 0, 34 + 15, 1, b'D']);
        assert_eq!(data.head()[6..], selection.revision());
        assert_eq!(data.body(), b"image/png\0bytes");
        assert!(Response::Unchanged(selection.revision()).body().is_empty());
    }

    #[test]
    fn diagnostics_never_contain_the_selection() {
        let selection = Selection::parse(b"image/png\0secret".to_vec()).unwrap();
        assert_eq!(format!("{selection:?}"), "Selection(16 bytes)");
    }
}
