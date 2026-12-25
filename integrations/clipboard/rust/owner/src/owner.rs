// SPDX-License-Identifier: GPL-3.0-or-later
//! One published value, from taking the clipboard until it is lost.

use std::error::Error;
use std::time::Instant;

use x11rb::protocol::xproto::{Timestamp, Window};

use crate::display::Display;
use crate::payload::Payload;
use crate::selection::{Atoms, Selection};

pub struct Owner {
    display: Display,
    selection: Selection,
    pub window: Window,
    pub timestamp: Timestamp,
}

impl Owner {
    /// Take the clipboard once everything is ready to answer requests.
    pub fn acquire(display: Display, payload: Payload) -> Result<Self, Box<dyn Error>> {
        let atoms = Atoms {
            clipboard: display.atom("CLIPBOARD")?,
            targets: display.atom("TARGETS")?,
            timestamp: display.atom("TIMESTAMP")?,
            multiple: display.atom("MULTIPLE")?,
            atom_pair: display.atom("ATOM_PAIR")?,
            incr: display.atom("INCR")?,
        };
        let mut formats = Vec::new();
        for (name, data) in payload.into_formats() {
            formats.push((display.atom(name)?, data));
        }
        let window = display.create_window()?;
        let timestamp = display
            .server_time(window)?
            .ok_or("could not obtain the X server timestamp")?;
        if !display.take_selection(atoms.clipboard, window, timestamp)? {
            return Err("could not acquire the clipboard".into());
        }
        let selection = Selection::new(atoms, timestamp, formats, display.chunk_size());
        Ok(Self {
            display,
            selection,
            window,
            timestamp,
        })
    }

    /// Answer requests until another client takes the clipboard and the
    /// streams that are still running end.
    pub fn run(mut self) -> Result<(), Box<dyn Error>> {
        while !self.selection.is_finished() {
            let event = self.display.next_event(self.selection.deadline())?;
            let now = Instant::now();
            match event {
                Some(event) => self.selection.handle(&self.display, event, now)?,
                None => self.selection.expire(&self.display, now)?,
            }
        }
        self.display.finish()?;
        Ok(())
    }
}
