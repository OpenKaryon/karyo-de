// SPDX-License-Identifier: GPL-3.0-or-later
//! The age of the PRIMARY selection. Reading it changes nothing.

use std::error::Error;
use std::time::Duration;

use x11rb::protocol::xproto::{Atom, AtomEnum, Timestamp};
use x11rb::protocol::Event;
use x11rb::NONE;

use crate::display::Display;

/// How long the owner of PRIMARY may take to answer.
const ANSWER_LIMIT: Duration = Duration::from_millis(500);

/// When PRIMARY was taken, or 0 without an owner that tells its time.
pub fn timestamp(display: &Display) -> Result<Timestamp, Box<dyn Error>> {
    let primary = Atom::from(AtomEnum::PRIMARY);
    if display.owner(primary)? == NONE {
        return Ok(0);
    }
    let window = display.create_window()?;
    let target = display.atom("TIMESTAMP")?;
    let property = display.atom("_KARYO_PRIMARY_TIME")?;
    display.request_selection(window, primary, target, property)?;
    let answer = display.wait_for(ANSWER_LIMIT, |event| match event {
        Event::SelectionNotify(answer) => Some(answer.property),
        _ => None,
    })?;
    if answer.unwrap_or(NONE) == NONE {
        return Ok(0);
    }
    let value = display.property(window, property, AtomEnum::ANY.into(), 4)?;
    if value.type_ != Atom::from(AtomEnum::INTEGER) && value.type_ != target {
        return Ok(0);
    }
    let time = value.value32().and_then(|mut values| values.next());
    Ok(time.unwrap_or(0))
}
