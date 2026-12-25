// SPDX-License-Identifier: GPL-3.0-or-later
//! The connection to the X server: events, the owner's window and requests
//! about the windows of other clients.

use std::time::{Duration, Instant};

use x11rb::connection::Connection;
use x11rb::errors::{ConnectError, ConnectionError, ReplyError, ReplyOrIdError};
use x11rb::protocol::xproto::{
    Atom, AtomEnum, ChangeWindowAttributesAux, ConnectionExt as _, CreateWindowAux, EventMask,
    GetPropertyReply, PropMode, SelectionNotifyEvent, SelectionRequestEvent, Timestamp, Window,
    WindowClass, SELECTION_NOTIFY_EVENT,
};
use x11rb::protocol::Event;
use x11rb::rust_connection::RustConnection;
use x11rb::wrapper::ConnectionExt as _;
use x11rb::{COPY_DEPTH_FROM_PARENT, COPY_FROM_PARENT, CURRENT_TIME, NONE};

use crate::selection::{Peers, Result};
use crate::wait;

/// How long the server may take to report its time.
const CLOCK_LIMIT: Duration = Duration::from_secs(5);

pub struct Display {
    connection: RustConnection,
    root: Window,
}

impl Display {
    /// Connect to the server named by the DISPLAY variable.
    pub fn open() -> Result<Self, ConnectError> {
        let (connection, screen) = RustConnection::connect(None)?;
        let root = connection.setup().roots[screen].root;
        Ok(Self { connection, root })
    }

    /// The most contents put into a property by one request.
    pub fn chunk_size(&self) -> usize {
        let request = usize::from(self.connection.setup().maximum_request_length) * 4;
        request.saturating_sub(128).min(65536)
    }

    pub fn atom(&self, name: &str) -> Result<Atom, ReplyError> {
        let cookie = self.connection.intern_atom(false, name.as_bytes())?;
        Ok(cookie.reply()?.atom)
    }

    /// Create a hidden window that reports changes of its properties.
    pub fn create_window(&self) -> Result<Window, ReplyOrIdError> {
        let window = self.connection.generate_id()?;
        self.connection.create_window(
            COPY_DEPTH_FROM_PARENT,
            window,
            self.root,
            0,
            0,
            1,
            1,
            0,
            WindowClass::INPUT_OUTPUT,
            COPY_FROM_PARENT,
            &CreateWindowAux::new().event_mask(EventMask::PROPERTY_CHANGE),
        )?;
        Ok(window)
    }

    /// The server's current time, which taking a selection requires.
    pub fn server_time(&self, window: Window) -> Result<Option<Timestamp>, ReplyError> {
        let clock = self.atom("_KARYO_CLIPBOARD_CLOCK")?;
        self.write_words(window, clock, AtomEnum::INTEGER.into(), &[0])?;
        let time = self.wait_for(CLOCK_LIMIT, |event| match event {
            Event::PropertyNotify(change) if change.atom == clock => Some(change.time),
            _ => None,
        })?;
        Ok(time)
    }

    /// The window owning a selection, or `NONE`.
    pub fn owner(&self, selection: Atom) -> Result<Window, ReplyError> {
        let cookie = self.connection.get_selection_owner(selection)?;
        Ok(cookie.reply()?.owner)
    }

    /// Take a selection. `false` means another client has it.
    pub fn take_selection(
        &self,
        selection: Atom,
        window: Window,
        time: Timestamp,
    ) -> Result<bool, ReplyError> {
        self.connection
            .set_selection_owner(window, selection, time)?;
        Ok(self.owner(selection)? == window)
    }

    /// Ask the owner of a selection to put `target` into a property.
    pub fn request_selection(
        &self,
        window: Window,
        selection: Atom,
        target: Atom,
        property: Atom,
    ) -> Result<()> {
        self.connection
            .convert_selection(window, selection, target, property, CURRENT_TIME)?;
        Ok(())
    }

    /// The first `length` 32-bit units of a property.
    pub fn property(
        &self,
        window: Window,
        property: Atom,
        type_: Atom,
        length: u32,
    ) -> Result<GetPropertyReply, ReplyError> {
        self.connection
            .get_property(false, window, property, type_, 0, length)?
            .reply()
    }

    /// What `find` returns for the first matching event within `limit`.
    pub fn wait_for<T>(
        &self,
        limit: Duration,
        find: impl Fn(&Event) -> Option<T>,
    ) -> Result<Option<T>> {
        let deadline = Instant::now() + limit;
        while Instant::now() < deadline {
            let Some(event) = self.next_event(Some(deadline))? else {
                break;
            };
            if let Some(found) = find(&event) {
                return Ok(Some(found));
            }
        }
        Ok(None)
    }

    /// The next event, or `None` if none is left when `deadline` passes.
    pub fn next_event(&self, deadline: Option<Instant>) -> Result<Option<Event>> {
        loop {
            // Flushing and waiting for replies also read events, after which
            // the socket stays silent. Look at the queue before sleeping.
            self.connection.flush()?;
            if let Some(event) = self.connection.poll_for_event()? {
                return Ok(Some(event));
            }
            let left = deadline.map(|time| time.saturating_duration_since(Instant::now()));
            if left == Some(Duration::ZERO) {
                return Ok(None);
            }
            wait::readable(self.connection.stream(), left)
                .map_err(|error| ConnectionError::IoError(error.into()))?;
        }
    }

    /// Let the server process every request before the connection closes.
    pub fn finish(&self) -> Result<(), ReplyError> {
        self.connection.sync()
    }
}

// Requests without a reply report a vanished window later, as an error event.
impl Peers for Display {
    fn read_atoms(
        &self,
        window: Window,
        property: Atom,
        type_: Atom,
        limit: u32,
    ) -> Result<Option<Vec<Atom>>> {
        let reply = match self.property(window, property, type_, limit) {
            Ok(reply) => reply,
            Err(ReplyError::ConnectionError(error)) => return Err(error),
            // The server refused the request: the window is gone.
            Err(_) => return Ok(None),
        };
        // Contents of another type are counted as unread, like a long rest.
        if reply.type_ == NONE || reply.bytes_after != 0 {
            return Ok(None);
        }
        Ok(reply.value32().map(|atoms| atoms.collect()))
    }

    fn write_bytes(&self, window: Window, property: Atom, type_: Atom, data: &[u8]) -> Result<()> {
        self.connection
            .change_property8(PropMode::REPLACE, window, property, type_, data)?;
        Ok(())
    }

    fn write_words(&self, window: Window, property: Atom, type_: Atom, data: &[u32]) -> Result<()> {
        self.connection
            .change_property32(PropMode::REPLACE, window, property, type_, data)?;
        Ok(())
    }

    fn watch(&self, window: Window) -> Result<()> {
        let events = EventMask::PROPERTY_CHANGE | EventMask::STRUCTURE_NOTIFY;
        let changes = ChangeWindowAttributesAux::new().event_mask(events);
        self.connection.change_window_attributes(window, &changes)?;
        Ok(())
    }

    fn unwatch(&self, window: Window) -> Result<()> {
        let changes = ChangeWindowAttributesAux::new().event_mask(EventMask::NO_EVENT);
        self.connection.change_window_attributes(window, &changes)?;
        Ok(())
    }

    fn notify(&self, request: &SelectionRequestEvent, property: Atom) -> Result<()> {
        let answer = SelectionNotifyEvent {
            response_type: SELECTION_NOTIFY_EVENT,
            sequence: 0,
            time: request.time,
            requestor: request.requestor,
            selection: request.selection,
            target: request.target,
            property,
        };
        self.connection
            .send_event(false, request.requestor, EventMask::NO_EVENT, answer)?;
        Ok(())
    }
}
