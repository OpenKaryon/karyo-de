// SPDX-License-Identifier: GPL-3.0-or-later
//! Incremental (INCR) transfers and what each of them still has to send.
//!
//! A requestor deletes the property after reading a piece, which asks for the
//! next one. An empty piece ends the stream.

use std::time::{Duration, Instant};

use x11rb::protocol::xproto::{Atom, Window};

use crate::payload::Bytes;

/// Streams served at once, over all requestors.
const MAX_STREAMS: usize = 32;
/// A requestor that reads nothing for this long is given up.
const IDLE_LIMIT: Duration = Duration::from_secs(15);

struct Stream {
    requestor: Window,
    property: Atom,
    target: Atom,
    data: Bytes,
    offset: usize,
    progress: Instant,
}

#[derive(Default)]
pub struct Transfers {
    streams: Vec<Stream>,
}

impl Transfers {
    pub fn is_empty(&self) -> bool {
        self.streams.is_empty()
    }

    pub fn is_full(&self) -> bool {
        self.streams.len() >= MAX_STREAMS
    }

    /// Whether this window still has a stream.
    pub fn serves(&self, requestor: Window) -> bool {
        self.streams
            .iter()
            .any(|stream| stream.requestor == requestor)
    }

    /// Add a stream. The property must not have one already.
    pub fn start(
        &mut self,
        requestor: Window,
        property: Atom,
        target: Atom,
        data: Bytes,
        now: Instant,
    ) {
        self.streams.push(Stream {
            requestor,
            property,
            target,
            data,
            offset: 0,
            progress: now,
        });
    }

    /// The next piece of at most `size` bytes with its target, or `None` if
    /// this property has no stream. An empty piece has ended the stream.
    pub fn next_piece(
        &mut self,
        requestor: Window,
        property: Atom,
        size: usize,
        now: Instant,
    ) -> Option<(Atom, &[u8])> {
        let index = self.position(requestor, property)?;
        let start = self.streams[index].offset;
        let end = self.streams[index].data.len().min(start + size);
        if start == end {
            let finished = self.streams.swap_remove(index);
            return Some((finished.target, &[]));
        }
        let stream = &mut self.streams[index];
        stream.offset = end;
        stream.progress = now;
        Some((stream.target, &stream.data[start..end]))
    }

    /// Drop the stream on this property. `true` if there was one.
    pub fn stop(&mut self, requestor: Window, property: Atom) -> bool {
        match self.position(requestor, property) {
            Some(index) => {
                self.streams.swap_remove(index);
                true
            }
            None => false,
        }
    }

    /// Drop every stream of a window that no longer exists.
    pub fn forget(&mut self, requestor: Window) {
        self.streams.retain(|stream| stream.requestor != requestor);
    }

    /// When the longest idle stream has to be given up.
    pub fn deadline(&self) -> Option<Instant> {
        self.streams
            .iter()
            .map(|stream| stream.progress + IDLE_LIMIT)
            .min()
    }

    /// Drop idle streams and return their windows.
    pub fn expire(&mut self, now: Instant) -> Vec<Window> {
        let mut windows = Vec::new();
        self.streams.retain(|stream| {
            let active = now < stream.progress + IDLE_LIMIT;
            if !active {
                windows.push(stream.requestor);
            }
            active
        });
        windows
    }

    fn position(&self, requestor: Window, property: Atom) -> Option<usize> {
        self.streams
            .iter()
            .position(|stream| stream.requestor == requestor && stream.property == property)
    }
}

#[cfg(test)]
mod tests {
    use std::rc::Rc;

    use super::*;

    const TARGET: Atom = 50;

    fn started(streams: &[(Window, Atom)], now: Instant) -> Transfers {
        let mut transfers = Transfers::default();
        for (requestor, property) in streams {
            let data = Rc::new(b"0123456789".to_vec());
            transfers.start(*requestor, *property, TARGET, data, now);
        }
        transfers
    }

    fn piece(data: &[u8]) -> Option<(Atom, &[u8])> {
        Some((TARGET, data))
    }

    #[test]
    fn a_stream_sends_every_byte_and_then_an_empty_piece() {
        let now = Instant::now();
        let mut transfers = started(&[(1, 2)], now);
        for expected in [&b"0123"[..], b"4567", b"89", b""] {
            assert!(!transfers.is_empty());
            assert_eq!(transfers.next_piece(1, 2, 4, now), piece(expected));
        }
        assert!(transfers.is_empty());
        assert_eq!(transfers.next_piece(1, 2, 4, now), None);
    }

    #[test]
    fn streams_are_told_apart_by_window_and_property() {
        let now = Instant::now();
        let mut transfers = started(&[(1, 2), (1, 3), (4, 2)], now);
        assert_eq!(transfers.next_piece(1, 2, 8, now), piece(b"01234567"));
        assert_eq!(transfers.next_piece(4, 2, 4, now), piece(b"0123"));
        assert_eq!(transfers.next_piece(1, 3, 4, now), piece(b"0123"));
        assert_eq!(transfers.next_piece(4, 3, 4, now), None);

        assert!(transfers.stop(1, 2));
        assert!(!transfers.stop(1, 2));
        assert!(transfers.serves(1));
        transfers.forget(1);
        assert!(!transfers.serves(1));
        assert!(transfers.serves(4));
    }

    #[test]
    fn the_number_of_streams_is_bounded() {
        let now = Instant::now();
        let streams: Vec<_> = (0..32).map(|property| (1, property)).collect();
        assert!(!started(&streams[..31], now).is_full());
        assert!(started(&streams, now).is_full());
    }

    #[test]
    fn progress_postpones_the_idle_limit() {
        let begin = Instant::now();
        let after = |seconds| begin + Duration::from_secs(seconds);
        let mut transfers = started(&[(1, 2), (3, 4)], begin);
        assert_eq!(transfers.deadline(), Some(after(15)));
        assert!(transfers.next_piece(1, 2, 4, after(10)).is_some());

        assert!(transfers.expire(after(14)).is_empty());
        assert_eq!(transfers.expire(after(15)), [3]);
        assert_eq!(transfers.deadline(), Some(after(25)));
        assert_eq!(transfers.expire(after(25)), [1]);
        assert_eq!(transfers.deadline(), None);
    }
}
