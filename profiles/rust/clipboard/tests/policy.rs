// SPDX-License-Identifier: GPL-3.0-or-later
//! Isolation, invalidation and limits of the cache, without any socket.
mod common;

use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

use common::{family, request, Families, PNG, TEXT};
use profile_clipboard_broker::broker::{Broker, CACHE_FAMILIES, CACHE_LIMIT};
use profile_clipboard_broker::error::Result;
use profile_clipboard_broker::families::{Family, Resolver};
use profile_clipboard_broker::wire::{cleared_revision, Response, Revision, LIMIT, ZERO};

struct Fixture {
    families: Families,
    broker: Broker<Families>,
}

impl Fixture {
    fn new() -> Self {
        let families = Families::example();
        Self { broker: Broker::new(families.clone()), families }
    }

    fn known(&self, uid: u32, operation: u8, known: &Revision, value: &[u8]) -> Response {
        self.broker.exchange(uid, request(operation, known, value)).unwrap()
    }

    fn send(&self, uid: u32, operation: u8, value: &[u8]) -> Response {
        self.known(uid, operation, &ZERO, value)
    }

    fn get(&self, uid: u32) -> Response {
        self.send(uid, b'G', b"")
    }
}

#[test]
fn a_selection_reaches_only_its_own_family_unchanged() {
    let fixture = Fixture::new();
    for value in [TEXT, PNG] {
        fixture.send(1001, b'U', value);
        assert_eq!(fixture.get(1002).body(), value);
        assert_eq!(fixture.get(1003), Response::Empty);
        for outsider in [0, 1000, 65534, u32::MAX] {
            assert!(!fixture.broker.authorized(outsider));
            assert_eq!(fixture.get(outsider), Response::Excluded);
            assert_eq!(fixture.send(outsider, b'U', TEXT), Response::Excluded);
        }
    }
    // The other family publishes independently of the first one.
    fixture.send(1003, b'U', TEXT);
    assert_eq!(fixture.get(1001).body(), PNG);
}

#[test]
fn a_seed_never_replaces_existing_state() {
    let fixture = Fixture::new();
    assert_eq!(fixture.send(1001, b'S', PNG).body(), PNG);
    assert_eq!(fixture.send(1002, b'S', TEXT).body(), PNG);
    assert_eq!(fixture.send(1002, b'U', TEXT).body(), TEXT);
    // An explicit clear is state too.
    assert_eq!(fixture.send(1001, b'C', b""), Response::Cleared(cleared_revision()));
    assert_eq!(fixture.send(1002, b'S', PNG), Response::Cleared(cleared_revision()));
}

#[test]
fn a_known_revision_is_not_repeated() {
    let fixture = Fixture::new();
    let empty_text = b"text/plain;charset=utf-8\0";
    let Response::Data(revision, _) = fixture.send(1001, b'U', empty_text) else {
        panic!("empty text is a selection");
    };
    assert_eq!(fixture.known(1002, b'G', &revision, b""), Response::Unchanged(revision));
    assert_eq!(fixture.get(1002).body(), empty_text);
    fixture.send(1001, b'C', b"");
    let cleared = cleared_revision();
    assert_eq!(fixture.known(1002, b'G', &revision, b""), Response::Cleared(cleared));
    assert_eq!(fixture.known(1002, b'G', &cleared, b""), Response::Unchanged(cleared));
}

#[test]
fn metadata_changes_forget_every_selection() {
    let fixture = Fixture::new();
    fixture.send(1001, b'U', TEXT);
    fixture.send(1003, b'U', PNG);
    fixture.families.change(|metadata| metadata.epoch += 1);
    // Even an outsider's request notices the change.
    assert!(!fixture.broker.authorized(0));
    assert_eq!(fixture.get(1001), Response::Empty);
    assert_eq!(fixture.get(1003), Response::Empty);
}

#[test]
fn a_changed_member_list_does_not_inherit_the_selection() {
    let fixture = Fixture::new();
    fixture.send(1001, b'U', TEXT);
    // Not even if the epoch failed to show the change.
    fixture.families.change(|metadata| {
        metadata.families.insert(1002, family(&["home", "new-work"]));
    });
    assert_eq!(fixture.get(1002), Response::Empty);
    fixture.families.change(|metadata| metadata.families.remove(&1002));
    assert_eq!(fixture.get(1002), Response::Excluded);
    assert_eq!(fixture.get(1001).body(), TEXT);
}

#[test]
fn untrusted_metadata_fails_closed_and_forgets() {
    let fixture = Fixture::new();
    fixture.send(1001, b'U', TEXT);
    fixture.families.change(|metadata| metadata.broken = true);
    assert!(!fixture.broker.authorized(1001));
    assert_eq!(fixture.get(1001), Response::Excluded);
    // The same epoch as before does not bring the old selection back.
    fixture.families.change(|metadata| metadata.broken = false);
    assert_eq!(fixture.get(1001), Response::Empty);
}

/// Fails if a check of the metadata starts before the previous one has ended.
#[derive(Default)]
struct OneAtATime(AtomicBool);

impl Resolver for OneAtATime {
    type Epoch = ();

    fn resolve(&self, _uid: u32) -> Result<((), Option<Family>)> {
        assert!(!self.0.swap(true, Ordering::AcqRel), "two checks overlap");
        thread::sleep(Duration::from_millis(5));
        self.0.store(false, Ordering::Release);
        Ok(((), Some(family(&["home", "work"]))))
    }
}

#[test]
fn metadata_checks_never_overlap() {
    // Otherwise a slow request could act on metadata that a newer check has
    // already replaced, and receive what its former family copies afterwards.
    let broker = Broker::new(OneAtATime::default());
    thread::scope(|scope| {
        for _ in 0..8 {
            scope.spawn(|| broker.exchange(1001, request(b'U', &ZERO, TEXT)).unwrap());
        }
    });
}

#[test]
fn malformed_requests_change_nothing() {
    let fixture = Fixture::new();
    fixture.send(1001, b'U', TEXT);
    let mut large = b"image/png\0".to_vec();
    large.resize(large.len() + LIMIT + 1, 0);
    for frame in [
        b"bad".to_vec(),
        request(b'X', &ZERO, b""),
        request(b'G', &ZERO, b"UID=1001"),
        request(b'U', &ZERO, b"text/html\0secret"),
        request(b'U', &ZERO, &large),
    ] {
        assert!(fixture.broker.exchange(1002, frame).is_err());
    }
    assert_eq!(fixture.get(1002).body(), TEXT);
}

/// One single-purpose family for each user ID from 2000 on.
fn numbered_families(fixture: &Fixture, count: usize) -> Vec<u32> {
    let users: Vec<u32> = (2000..).take(count).collect();
    fixture.families.change(|metadata| {
        for uid in &users {
            let name = format!("user{uid}");
            metadata.families.insert(*uid, family(&[&name, "shared"]));
        }
    });
    users
}

#[test]
fn the_family_limit_evicts_the_least_recently_used() {
    let fixture = Fixture::new();
    let users = numbered_families(&fixture, CACHE_FAMILIES + 1);
    let (newest, earlier) = users.split_last().unwrap();
    for uid in earlier {
        fixture.send(*uid, b'U', TEXT);
    }
    // Reading counts as use, so the second family is now the oldest.
    assert_eq!(fixture.get(earlier[0]).body(), TEXT);
    fixture.send(*newest, b'U', PNG);
    assert_eq!(fixture.get(earlier[1]), Response::Empty);
    for uid in earlier.iter().filter(|uid| **uid != earlier[1]) {
        assert_eq!(fixture.get(*uid).body(), TEXT);
    }
    assert_eq!(fixture.get(*newest).body(), PNG);
}

#[test]
fn the_size_limit_evicts_the_oldest_but_never_the_current_selection() {
    let fixture = Fixture::new();
    let mut largest = b"image/png\0".to_vec();
    largest.resize(largest.len() + LIMIT, 1);
    // The MIME types count too, so one family less than the ratio suggests fits.
    let users = numbered_families(&fixture, CACHE_LIMIT / LIMIT);
    for uid in &users {
        assert!(fixture.send(*uid, b'U', &largest).body() == largest);
    }
    assert_eq!(fixture.get(users[0]), Response::Empty);
    for uid in &users[1..] {
        assert!(fixture.get(*uid).body() == largest);
    }
}
