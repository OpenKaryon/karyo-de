// SPDX-License-Identifier: GPL-3.0-or-later
//! Volatile family selections and the only lock of the broker.
//!
//! One mutex covers the metadata check and the cache change that it authorizes.
//! A slow request therefore cannot restore an epoch, or a selection, that a
//! newer check has already invalidated.
use std::sync::{Mutex, MutexGuard};

use crate::accounts::Account;
use crate::error::Result;
use crate::families::{Family, Resolver};
use crate::wire::{self, Operation, Request, Response, Revision, Selection};

/// Total size of all cached selections, including their MIME types.
pub const CACHE_LIMIT: usize = 32 * 1024 * 1024;
pub const CACHE_FAMILIES: usize = 16;

pub struct Broker<R: Resolver> {
    resolver: R,
    cache: Mutex<Cache<R::Epoch>>,
}

impl<R: Resolver> Broker<R> {
    pub fn new(resolver: R) -> Self {
        let cache = Cache { epoch: None, entries: Vec::new() };
        Self { resolver, cache: Mutex::new(cache) }
    }

    pub fn authorized(&self, uid: u32) -> bool {
        self.cache().family(&self.resolver, uid).is_some()
    }

    /// Answer one frame of the peer that the kernel identified as `uid`.
    pub fn exchange(&self, uid: u32, frame: Vec<u8>) -> Result<Response> {
        let Request { known, operation } = Request::parse(frame)?;
        let mut cache = self.cache();
        // The peer may have lost its family while it was sending the request.
        let Some(family) = cache.family(&self.resolver, uid) else {
            return Ok(Response::Excluded);
        };
        let current = cache.take(&family);
        let entry = match operation {
            Operation::Get => current,
            Operation::Seed(selection) => current.or_else(|| Some(Entry::selected(selection))),
            Operation::Update(selection) => Some(Entry::selected(selection)),
            Operation::Clear => Some(Entry::cleared()),
        };
        let Some(entry) = entry else {
            return Ok(Response::Empty);
        };
        let response = entry.response(&known);
        cache.store(family, entry);
        Ok(response)
    }

    /// A panic under the lock leaves an unknown state, so all of it is dropped.
    fn cache(&self) -> MutexGuard<'_, Cache<R::Epoch>> {
        self.cache.lock().unwrap_or_else(|poisoned| {
            self.cache.clear_poison();
            let mut cache = poisoned.into_inner();
            cache.forget();
            cache
        })
    }
}

/// The latest state of one family.
struct Entry {
    revision: Revision,
    /// Absent after an explicit clear.
    selection: Option<Selection>,
}

impl Entry {
    fn selected(selection: Selection) -> Self {
        Self { revision: selection.revision(), selection: Some(selection) }
    }

    fn cleared() -> Self {
        Self { revision: wire::cleared_revision(), selection: None }
    }

    fn size(&self) -> usize {
        self.selection.as_ref().map_or(0, |selection| selection.as_bytes().len())
    }

    fn response(&self, known: &Revision) -> Response {
        match &self.selection {
            _ if self.revision == *known => Response::Unchanged(self.revision),
            Some(selection) => Response::Data(self.revision, selection.clone()),
            None => Response::Cleared(self.revision),
        }
    }
}

struct Cache<E> {
    /// The metadata that authorized all entries; `None` after a failed check.
    epoch: Option<E>,
    /// Least recently used first.
    entries: Vec<(Family, Entry)>,
}

impl<E: PartialEq> Cache<E> {
    /// Check the metadata again and drop everything that it no longer covers.
    fn family<R: Resolver<Epoch = E>>(&mut self, resolver: &R, uid: u32) -> Option<Family> {
        let Ok((epoch, family)) = resolver.resolve(uid) else {
            self.forget();
            return None;
        };
        if self.epoch.as_ref() != Some(&epoch) {
            self.forget();
            self.epoch = Some(epoch);
        }
        family
    }

    fn forget(&mut self) {
        self.entries.clear();
        self.epoch = None;
    }

    fn take(&mut self, family: &[Account]) -> Option<Entry> {
        let index = self.entries.iter().position(|(owner, _)| owner.as_slice() == family)?;
        Some(self.entries.remove(index).1)
    }

    /// Keep an entry as the most recent one and evict the oldest beyond the
    /// limits. One selection is always smaller than the total.
    fn store(&mut self, family: Family, entry: Entry) {
        self.entries.push((family, entry));
        while self.entries.len() > CACHE_FAMILIES || self.size() > CACHE_LIMIT {
            self.entries.remove(0);
        }
    }

    fn size(&self) -> usize {
        self.entries.iter().map(|(_, entry)| entry.size()).sum()
    }
}
