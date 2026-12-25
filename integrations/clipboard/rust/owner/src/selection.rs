// SPDX-License-Identifier: GPL-3.0-or-later
//! Answers to selection requests, following chapter 2 of the ICCCM.
//!
//! This module decides what to send and [`Peers`] sends it, so the protocol
//! can be tested without an X server.

use std::rc::Rc;
use std::time::Instant;

use x11rb::errors::ConnectionError;
use x11rb::protocol::xproto::{Atom, AtomEnum, Property, SelectionRequestEvent, Timestamp, Window};
use x11rb::protocol::{ErrorKind, Event};
use x11rb::NONE;

use crate::payload::Bytes;
use crate::transfers::Transfers;

/// Atoms accepted in one MULTIPLE request, two for each conversion.
const MAX_PAIR_ATOMS: u32 = 2048;

pub type Result<T, E = ConnectionError> = std::result::Result<T, E>;

/// Requests about the windows of other clients.
///
/// Such a window can disappear at any moment, which is not an error here.
/// Only a failed connection to the server is, and it ends the owner.
pub trait Peers {
    /// The `type_` atoms in a property. `None` if it is missing, has another
    /// type or more than `limit` atoms, or if the window is gone.
    fn read_atoms(
        &self,
        window: Window,
        property: Atom,
        type_: Atom,
        limit: u32,
    ) -> Result<Option<Vec<Atom>>>;

    fn write_bytes(&self, window: Window, property: Atom, type_: Atom, data: &[u8]) -> Result<()>;

    fn write_words(&self, window: Window, property: Atom, type_: Atom, data: &[u32]) -> Result<()>;

    /// Receive the window's property deletions and its destruction.
    fn watch(&self, window: Window) -> Result<()>;

    fn unwatch(&self, window: Window) -> Result<()>;

    /// Send SelectionNotify. A `NONE` property is a refusal.
    fn notify(&self, request: &SelectionRequestEvent, property: Atom) -> Result<()>;
}

/// Atoms of the protocol itself. The offered formats bring their own.
pub struct Atoms {
    pub clipboard: Atom,
    pub targets: Atom,
    pub timestamp: Atom,
    pub multiple: Atom,
    pub atom_pair: Atom,
    pub incr: Atom,
}

enum Answer {
    /// A property type and its values.
    Metadata(Atom, Vec<u32>),
    /// The value in the requested format.
    Contents(Bytes),
}

pub struct Selection {
    atoms: Atoms,
    timestamp: Timestamp,
    formats: Vec<(Atom, Bytes)>,
    chunk_size: usize,
    transfers: Transfers,
    owned: bool,
}

impl Selection {
    /// A selection taken at `timestamp`. Contents longer than `chunk_size`
    /// bytes are sent incrementally.
    pub fn new(
        atoms: Atoms,
        timestamp: Timestamp,
        formats: Vec<(Atom, Bytes)>,
        chunk_size: usize,
    ) -> Self {
        Self {
            atoms,
            timestamp,
            formats,
            chunk_size,
            transfers: Transfers::default(),
            owned: true,
        }
    }

    /// The selection is lost and every stream has ended.
    pub fn is_finished(&self) -> bool {
        !self.owned && self.transfers.is_empty()
    }

    /// When [`Self::expire`] has to be called.
    pub fn deadline(&self) -> Option<Instant> {
        self.transfers.deadline()
    }

    /// Give up streams whose requestors stopped reading.
    pub fn expire(&mut self, peers: &impl Peers, now: Instant) -> Result<()> {
        for requestor in self.transfers.expire(now) {
            self.release(peers, requestor)?;
        }
        Ok(())
    }

    pub fn handle(&mut self, peers: &impl Peers, event: Event, now: Instant) -> Result<()> {
        match event {
            Event::SelectionRequest(request) => return self.respond(peers, &request, now),
            Event::PropertyNotify(change) if change.state == Property::DELETE => {
                return self.continue_stream(peers, change.window, change.atom, now);
            }
            Event::SelectionClear(_) => self.owned = false,
            Event::DestroyNotify(destroyed) => self.transfers.forget(destroyed.window),
            // The window was gone before it could be watched.
            Event::Error(error) if matches!(error.error_kind, ErrorKind::Window) => {
                self.transfers.forget(error.bad_value);
            }
            _ => {}
        }
        Ok(())
    }

    fn respond(
        &mut self,
        peers: &impl Peers,
        request: &SelectionRequestEvent,
        now: Instant,
    ) -> Result<()> {
        let requestor = request.requestor;
        // Obsolete clients name no property and expect the target's name.
        let property = if request.property == NONE {
            request.target
        } else {
            request.property
        };
        let accepted = if !self.owned || request.selection != self.atoms.clipboard {
            false
        } else if request.target == self.atoms.multiple && request.property != NONE {
            self.convert_multiple(peers, requestor, property, now)?
        } else {
            self.convert(peers, requestor, request.target, property, now)?
        };
        peers.notify(request, if accepted { property } else { NONE })
    }

    /// Convert every listed pair of a target and a property. The list goes
    /// back to the requestor with `NONE` as the property of refused pairs.
    fn convert_multiple(
        &mut self,
        peers: &impl Peers,
        requestor: Window,
        property: Atom,
        now: Instant,
    ) -> Result<bool> {
        let type_ = self.atoms.atom_pair;
        let list = peers.read_atoms(requestor, property, type_, MAX_PAIR_ATOMS)?;
        let Some(mut list) = list.filter(|atoms| atoms.len() % 2 == 0) else {
            return Ok(false);
        };
        self.abandon(peers, requestor, property)?;
        for pair in list.chunks_exact_mut(2) {
            let (target, destination) = (pair[0], pair[1]);
            let converted = destination != NONE
                && target != self.atoms.multiple
                && self.convert(peers, requestor, target, destination, now)?;
            if !converted {
                pair[1] = NONE;
            }
        }
        peers.write_words(requestor, property, type_, &list)?;
        Ok(true)
    }

    /// Put one target into a property. `false` means it is refused.
    fn convert(
        &mut self,
        peers: &impl Peers,
        requestor: Window,
        target: Atom,
        property: Atom,
        now: Instant,
    ) -> Result<bool> {
        let Some(answer) = self.answer(target) else {
            return Ok(false);
        };
        self.abandon(peers, requestor, property)?;
        match answer {
            Answer::Metadata(type_, values) => {
                peers.write_words(requestor, property, type_, &values)?;
            }
            Answer::Contents(data) if data.len() <= self.chunk_size => {
                peers.write_bytes(requestor, property, target, &data)?;
            }
            Answer::Contents(data) => {
                if self.transfers.is_full() {
                    return Ok(false);
                }
                // Watch first: deleting the INCR property asks for data.
                let size = [data.len() as u32];
                peers.watch(requestor)?;
                peers.write_words(requestor, property, self.atoms.incr, &size)?;
                self.transfers.start(requestor, property, target, data, now);
            }
        }
        Ok(true)
    }

    fn answer(&self, target: Atom) -> Option<Answer> {
        let atoms = &self.atoms;
        if target == atoms.targets {
            let mut targets = vec![atoms.targets, atoms.timestamp, atoms.multiple];
            targets.extend(self.formats.iter().map(|(format, _)| *format));
            return Some(Answer::Metadata(AtomEnum::ATOM.into(), targets));
        }
        if target == atoms.timestamp {
            let time = vec![self.timestamp];
            return Some(Answer::Metadata(AtomEnum::INTEGER.into(), time));
        }
        let mut formats = self.formats.iter();
        let (_, data) = formats.find(|(format, _)| *format == target)?;
        Some(Answer::Contents(Rc::clone(data)))
    }

    /// The requestor has read a piece and waits for the next one.
    fn continue_stream(
        &mut self,
        peers: &impl Peers,
        requestor: Window,
        property: Atom,
        now: Instant,
    ) -> Result<()> {
        let size = self.chunk_size;
        let next = self.transfers.next_piece(requestor, property, size, now);
        let Some((target, piece)) = next else {
            return Ok(());
        };
        peers.write_bytes(requestor, property, target, piece)?;
        if piece.is_empty() {
            self.release(peers, requestor)?;
        }
        Ok(())
    }

    /// End a stream whose property is about to receive another answer.
    fn abandon(&mut self, peers: &impl Peers, requestor: Window, property: Atom) -> Result<()> {
        if self.transfers.stop(requestor, property) {
            self.release(peers, requestor)?;
        }
        Ok(())
    }

    /// Stop watching a window that has no stream left.
    fn release(&self, peers: &impl Peers, requestor: Window) -> Result<()> {
        if self.transfers.serves(requestor) {
            return Ok(());
        }
        peers.unwatch(requestor)
    }
}

#[cfg(test)]
mod tests;
