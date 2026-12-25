// SPDX-License-Identifier: GPL-3.0-or-later
//! The protocol against a stand-in that records what would be sent.

use std::cell::RefCell;
use std::io;
use std::time::Duration;

use x11rb::protocol::xproto::{
    DestroyNotifyEvent, PropertyNotifyEvent, SelectionClearEvent, DESTROY_NOTIFY_EVENT,
    PROPERTY_NOTIFY_EVENT, SELECTION_CLEAR_EVENT, SELECTION_REQUEST_EVENT,
};
use x11rb::x11_utils::X11Error;

use super::*;
use crate::payload::{Kind, Payload};

const REQUESTOR: Window = 7;
const OUT: Atom = 900;
const PAIRS: Atom = 910;
/// A target that no value offers.
const OTHER: Atom = 920;
const TAKEN_AT: Timestamp = 4242;
/// The predefined ATOM and INTEGER atoms.
const ATOM: Atom = 4;
const INTEGER: Atom = 19;
/// Ten bytes: two full pieces and a short one with [`CHUNK`].
const IMAGE: &[u8] = b"\x89PNG\r\n\x1a\nab";
const CHUNK: usize = 4;
/// A chunk size that no test value reaches.
const WHOLE: usize = 100;

fn atom(name: &str) -> Atom {
    const NAMES: [&str; 13] = [
        "CLIPBOARD",
        "TARGETS",
        "TIMESTAMP",
        "MULTIPLE",
        "ATOM_PAIR",
        "INCR",
        "UTF8_STRING",
        "text/plain;charset=utf-8",
        "text/plain",
        "STRING",
        "text/uri-list",
        "x-special/gnome-copied-files",
        "image/png",
    ];
    let index = NAMES.iter().position(|known| *known == name);
    100 + index.expect("a known atom") as Atom
}

#[derive(Debug, PartialEq)]
enum Call {
    Words(Atom, Atom, Vec<u32>),
    Bytes(Atom, Atom, Vec<u8>),
    Watch,
    Unwatch,
    Notify(Atom, Atom),
}

/// `property` receives metadata of type `type_`.
fn words(property: Atom, type_: Atom, data: &[u32]) -> Call {
    Call::Words(property, type_, data.to_vec())
}

/// `property` receives contents in the format `target`.
fn bytes(property: Atom, target: Atom, data: &[u8]) -> Call {
    Call::Bytes(property, target, data.to_vec())
}

#[derive(Default)]
struct Recorder {
    calls: RefCell<Vec<Call>>,
    /// The requestor's MULTIPLE list.
    pairs: Option<Vec<Atom>>,
    disconnected: bool,
}

impl Recorder {
    fn record(&self, window: Window, call: Call) -> Result<()> {
        assert_eq!(window, REQUESTOR);
        if self.disconnected {
            let error = io::Error::from(io::ErrorKind::BrokenPipe);
            return Err(ConnectionError::IoError(error));
        }
        self.calls.borrow_mut().push(call);
        Ok(())
    }
}

impl Peers for Recorder {
    fn read_atoms(
        &self,
        window: Window,
        property: Atom,
        type_: Atom,
        limit: u32,
    ) -> Result<Option<Vec<Atom>>> {
        assert_eq!((window, property), (REQUESTOR, PAIRS));
        assert_eq!((type_, limit), (atom("ATOM_PAIR"), 2048));
        Ok(self.pairs.clone())
    }

    fn write_bytes(&self, window: Window, property: Atom, type_: Atom, data: &[u8]) -> Result<()> {
        self.record(window, bytes(property, type_, data))
    }

    fn write_words(&self, window: Window, property: Atom, type_: Atom, data: &[u32]) -> Result<()> {
        self.record(window, words(property, type_, data))
    }

    fn watch(&self, window: Window) -> Result<()> {
        self.record(window, Call::Watch)
    }

    fn unwatch(&self, window: Window) -> Result<()> {
        self.record(window, Call::Unwatch)
    }

    fn notify(&self, request: &SelectionRequestEvent, property: Atom) -> Result<()> {
        self.record(request.requestor, Call::Notify(request.target, property))
    }
}

/// One owner and its only requestor.
struct Exchange {
    selection: Selection,
    server: Recorder,
    now: Instant,
}

impl Exchange {
    fn new(kind: Kind, value: &[u8], chunk_size: usize) -> Self {
        let atoms = Atoms {
            clipboard: atom("CLIPBOARD"),
            targets: atom("TARGETS"),
            timestamp: atom("TIMESTAMP"),
            multiple: atom("MULTIPLE"),
            atom_pair: atom("ATOM_PAIR"),
            incr: atom("INCR"),
        };
        let payload = Payload::read(kind, value).unwrap().expect("accepted");
        let formats = payload.into_formats().into_iter();
        let formats = formats.map(|(name, data)| (atom(name), data)).collect();
        Self {
            selection: Selection::new(atoms, TAKEN_AT, formats, chunk_size),
            server: Recorder::default(),
            now: Instant::now(),
        }
    }

    fn send(&mut self, event: Event) -> Vec<Call> {
        let handled = self.selection.handle(&self.server, event, self.now);
        handled.expect("a working connection");
        self.server.calls.take()
    }

    fn request(&mut self, target: Atom, property: Atom) -> Vec<Call> {
        self.send(request(atom("CLIPBOARD"), target, property))
    }

    /// The requestor reads and deletes a property.
    fn consume(&mut self, property: Atom) -> Vec<Call> {
        self.send(property_event(property, Property::DELETE))
    }

    /// Request the image as a stream and expect it to be announced.
    fn start_stream(&mut self, property: Atom) {
        let png = atom("image/png");
        let expected = [
            Call::Watch,
            words(property, atom("INCR"), &[10]),
            Call::Notify(png, property),
        ];
        assert_eq!(self.request(png, property), expected);
    }

    fn lose(&mut self) {
        let event = Event::SelectionClear(SelectionClearEvent {
            response_type: SELECTION_CLEAR_EVENT,
            sequence: 0,
            time: 0,
            owner: 1,
            selection: atom("CLIPBOARD"),
        });
        assert_eq!(self.send(event), []);
    }
}

fn request(selection: Atom, target: Atom, property: Atom) -> Event {
    Event::SelectionRequest(SelectionRequestEvent {
        response_type: SELECTION_REQUEST_EVENT,
        sequence: 0,
        time: 0,
        owner: 1,
        requestor: REQUESTOR,
        selection,
        target,
        property,
    })
}

fn property_event(atom: Atom, state: Property) -> Event {
    Event::PropertyNotify(PropertyNotifyEvent {
        response_type: PROPERTY_NOTIFY_EVENT,
        sequence: 0,
        window: REQUESTOR,
        atom,
        time: 0,
        state,
    })
}

#[test]
fn targets_lists_metadata_and_every_format() {
    let text = [
        "UTF8_STRING",
        "text/plain;charset=utf-8",
        "text/plain",
        "STRING",
    ];
    let files = ["text/uri-list", "x-special/gnome-copied-files"];
    let cases: [(Kind, &[u8], &[&str]); 3] = [
        (Kind::Text, b"text", &text),
        (Kind::Files, b"file:///tmp/a\r\n", &files),
        (Kind::Png, IMAGE, &["image/png"]),
    ];
    for (kind, value, formats) in cases {
        let mut targets = vec![atom("TARGETS"), atom("TIMESTAMP"), atom("MULTIPLE")];
        targets.extend(formats.iter().map(|name| atom(name)));
        let mut exchange = Exchange::new(kind, value, WHOLE);
        let expected = [
            words(OUT, ATOM, &targets),
            Call::Notify(atom("TARGETS"), OUT),
        ];
        assert_eq!(exchange.request(atom("TARGETS"), OUT), expected);
    }
}

#[test]
fn timestamp_is_the_time_the_selection_was_taken() {
    let mut exchange = Exchange::new(Kind::Png, IMAGE, WHOLE);
    let expected = [
        words(OUT, INTEGER, &[TAKEN_AT]),
        Call::Notify(atom("TIMESTAMP"), OUT),
    ];
    for _ in 0..2 {
        assert_eq!(exchange.request(atom("TIMESTAMP"), OUT), expected);
    }
}

#[test]
fn contents_have_the_requested_type() {
    let text = "ß".as_bytes();
    let uri: &[u8] = b"file:///tmp/a\r\n";
    let copied: &[u8] = b"copy\nfile:///tmp/a";
    let cases: [(Kind, &[u8], &str, &[u8]); 7] = [
        (Kind::Text, text, "UTF8_STRING", text),
        (Kind::Text, text, "text/plain;charset=utf-8", text),
        (Kind::Text, text, "text/plain", text),
        (Kind::Text, text, "STRING", b"\xdf"),
        (Kind::Files, uri, "text/uri-list", uri),
        (Kind::Files, uri, "x-special/gnome-copied-files", copied),
        (Kind::Png, IMAGE, "image/png", IMAGE),
    ];
    for (kind, value, name, expected) in cases {
        let target = atom(name);
        let calls = Exchange::new(kind, value, WHOLE).request(target, OUT);
        let expected = [bytes(OUT, target, expected), Call::Notify(target, OUT)];
        assert_eq!(calls, expected, "{name}");
    }
}

#[test]
fn other_targets_and_selections_are_refused() {
    let mut exchange = Exchange::new(Kind::Png, IMAGE, WHOLE);
    for target in [OTHER, atom("UTF8_STRING"), atom("text/uri-list")] {
        let refusal = [Call::Notify(target, NONE)];
        assert_eq!(exchange.request(target, OUT), refusal);
    }
    let png = atom("image/png");
    let primary = AtomEnum::PRIMARY.into();
    let calls = exchange.send(request(primary, png, OUT));
    assert_eq!(calls, [Call::Notify(png, NONE)]);
}

#[test]
fn obsolete_requestors_read_the_property_named_like_the_target() {
    let mut exchange = Exchange::new(Kind::Text, b"text", WHOLE);
    let target = atom("UTF8_STRING");
    let expected = [bytes(target, target, b"text"), Call::Notify(target, target)];
    assert_eq!(exchange.request(target, NONE), expected);

    // MULTIPLE cannot be used without a property.
    let multiple = atom("MULTIPLE");
    let refusal = [Call::Notify(multiple, NONE)];
    assert_eq!(exchange.request(multiple, NONE), refusal);
}

#[test]
fn multiple_converts_pairs_and_marks_refused_ones() {
    let (png, time, multiple) = (atom("image/png"), atom("TIMESTAMP"), atom("MULTIPLE"));
    let mut exchange = Exchange::new(Kind::Png, IMAGE, WHOLE);
    let requested = vec![png, 10, time, 11, OTHER, 12, png, NONE, multiple, 13];
    let answered = [png, 10, time, 11, OTHER, NONE, png, NONE, multiple, NONE];
    exchange.server.pairs = Some(requested);
    let expected = [
        bytes(10, png, IMAGE),
        words(11, INTEGER, &[TAKEN_AT]),
        words(PAIRS, atom("ATOM_PAIR"), &answered),
        Call::Notify(multiple, PAIRS),
    ];
    assert_eq!(exchange.request(multiple, PAIRS), expected);
}

#[test]
fn unusable_multiple_lists_are_refused_as_a_whole() {
    let multiple = atom("MULTIPLE");
    let mut exchange = Exchange::new(Kind::Png, IMAGE, WHOLE);
    for list in [None, Some(vec![atom("image/png")])] {
        exchange.server.pairs = list;
        let refusal = [Call::Notify(multiple, NONE)];
        assert_eq!(exchange.request(multiple, PAIRS), refusal);
    }
}

#[test]
fn long_contents_are_streamed_until_an_empty_piece() {
    let png = atom("image/png");
    let mut exchange = Exchange::new(Kind::Png, IMAGE, CHUNK);
    exchange.start_stream(OUT);

    // Neither our own writes nor other properties advance the stream.
    let written = property_event(OUT, Property::NEW_VALUE);
    assert_eq!(exchange.send(written), []);
    assert_eq!(exchange.consume(OUT + 1), []);

    assert_eq!(exchange.consume(OUT), [bytes(OUT, png, &IMAGE[..4])]);
    assert_eq!(exchange.consume(OUT), [bytes(OUT, png, &IMAGE[4..8])]);
    assert_eq!(exchange.consume(OUT), [bytes(OUT, png, &IMAGE[8..])]);
    let last = [bytes(OUT, png, b""), Call::Unwatch];
    assert_eq!(exchange.consume(OUT), last);
    assert_eq!(exchange.consume(OUT), []);
}

#[test]
fn contents_of_exactly_one_chunk_are_not_streamed() {
    let png = atom("image/png");
    let expected = [bytes(OUT, png, IMAGE), Call::Notify(png, OUT)];
    let mut exchange = Exchange::new(Kind::Png, IMAGE, IMAGE.len());
    assert_eq!(exchange.request(png, OUT), expected);
}

#[test]
fn multiple_starts_at_most_32_streams() {
    let png = atom("image/png");
    let mut exchange = Exchange::new(Kind::Png, IMAGE, CHUNK);
    exchange.server.pairs = Some((1..=40).flat_map(|out| [png, out]).collect());
    let calls = exchange.request(atom("MULTIPLE"), PAIRS);

    let started = calls.iter().filter(|call| **call == Call::Watch);
    assert_eq!(started.count(), 32);
    let accepted = |out: Atom| if out <= 32 { out } else { NONE };
    let answered: Vec<_> = (1..=40).flat_map(|out| [png, accepted(out)]).collect();
    assert!(calls.contains(&words(PAIRS, atom("ATOM_PAIR"), &answered)));

    // A stream that is already running can still be restarted.
    let refusal = [Call::Notify(png, NONE)];
    assert_eq!(exchange.request(png, 33), refusal);
    exchange.start_stream(32);
}

#[test]
fn a_new_request_replaces_an_abandoned_stream() {
    let (png, time) = (atom("image/png"), atom("TIMESTAMP"));
    let mut exchange = Exchange::new(Kind::Png, IMAGE, CHUNK);
    exchange.start_stream(OUT);
    let expected = [
        Call::Unwatch,
        words(OUT, INTEGER, &[TAKEN_AT]),
        Call::Notify(time, OUT),
    ];
    assert_eq!(exchange.request(time, OUT), expected);
    assert_eq!(exchange.consume(OUT), []);

    // A refused target leaves the running stream alone.
    exchange.start_stream(OUT);
    let refusal = [Call::Notify(OTHER, NONE)];
    assert_eq!(exchange.request(OTHER, OUT), refusal);
    assert_eq!(exchange.consume(OUT), [bytes(OUT, png, &IMAGE[..4])]);
}

#[test]
fn a_vanished_requestor_takes_its_streams_along() {
    let destroyed = Event::DestroyNotify(DestroyNotifyEvent {
        response_type: DESTROY_NOTIFY_EVENT,
        sequence: 0,
        event: REQUESTOR,
        window: REQUESTOR,
    });
    // The server's answer when the window was already gone.
    let bad_window = Event::Error(X11Error {
        error_kind: ErrorKind::Window,
        error_code: 3,
        sequence: 0,
        bad_value: REQUESTOR,
        minor_opcode: 0,
        major_opcode: 2,
        extension_name: None,
        request_name: None,
    });
    for event in [destroyed, bad_window] {
        let mut exchange = Exchange::new(Kind::Png, IMAGE, CHUNK);
        exchange.start_stream(OUT);
        exchange.start_stream(OUT + 1);
        exchange.lose();
        assert!(!exchange.selection.is_finished());
        assert_eq!(exchange.send(event), []);
        assert!(exchange.selection.is_finished());
    }
}

#[test]
fn losing_the_selection_only_finishes_running_streams() {
    let png = atom("image/png");
    let mut exchange = Exchange::new(Kind::Png, IMAGE, CHUNK);
    assert!(!exchange.selection.is_finished());
    exchange.start_stream(OUT);
    exchange.lose();

    let refusal = [Call::Notify(png, NONE)];
    assert_eq!(exchange.request(png, OUT + 1), refusal);
    for _ in 0..4 {
        assert!(!exchange.selection.is_finished());
        assert!(!exchange.consume(OUT).is_empty());
    }
    assert!(exchange.selection.is_finished());

    let mut idle = Exchange::new(Kind::Png, IMAGE, CHUNK);
    idle.lose();
    assert!(idle.selection.is_finished());
}

#[test]
fn a_requestor_that_stops_reading_is_given_up() {
    let mut exchange = Exchange::new(Kind::Png, IMAGE, CHUNK);
    assert_eq!(exchange.selection.deadline(), None);
    exchange.start_stream(OUT);
    exchange.lose();

    let deadline = exchange.now + Duration::from_secs(15);
    assert_eq!(exchange.selection.deadline(), Some(deadline));
    let selection = &mut exchange.selection;
    selection.expire(&exchange.server, exchange.now).unwrap();
    assert!(!selection.is_finished());
    selection.expire(&exchange.server, deadline).unwrap();
    assert!(selection.is_finished());
    assert_eq!(exchange.server.calls.take(), [Call::Unwatch]);
}

#[test]
fn a_failed_connection_ends_the_owner() {
    let mut exchange = Exchange::new(Kind::Png, IMAGE, WHOLE);
    exchange.server.disconnected = true;
    let event = request(atom("CLIPBOARD"), atom("image/png"), OUT);
    let handled = exchange
        .selection
        .handle(&exchange.server, event, exchange.now);
    assert!(handled.is_err());
}
