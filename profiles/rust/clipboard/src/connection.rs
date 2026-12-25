// SPDX-License-Identifier: GPL-3.0-or-later
//! One request and one reply with a peer that the kernel identified.
use std::io::{self, Read, Write};
use std::net::Shutdown;
use std::os::unix::net::UnixStream;
use std::time::{Duration, Instant};

use crate::broker::Broker;
use crate::error::Result;
use crate::families::Resolver;
use crate::sockopt::peer_uid;
use crate::wire::{self, Response};

/// Bounds the wait for each received block, for each sent buffer as a whole and
/// for a refused peer to hang up.
const TIMEOUT: Duration = Duration::from_secs(2);
/// Bounds a whole request. The ordinary client gives up sending after 3 seconds,
/// so together with a pause of `TIMEOUT` it always stays below this limit.
const REQUEST_TIMEOUT: Duration = Duration::from_secs(6);
/// A write of this size waits for socket memory at most once.
const CHUNK: usize = 32 * 1024;

/// Answer one request and return the reply that was sent. Every error ends in a
/// closed connection. The caller must not log peers, requests or selections.
pub fn serve<R: Resolver>(stream: &UnixStream, broker: &Broker<R>) -> Result<Response> {
    let uid = peer_uid(stream)?;
    // Refuse outsiders before accepting a potentially large body.
    let response = if broker.authorized(uid) {
        broker.exchange(uid, wire::read_frame(Incoming::within(stream, REQUEST_TIMEOUT))?)?
    } else {
        Response::Excluded
    };
    send_all(stream, &response.head())?;
    send_all(stream, response.body())?;
    Ok(response)
}

/// Discard what a refused peer still sends until it hangs up. Clients send their
/// request before they read the reply. If the connection was closed at once, they
/// could fail while sending and never learn that they were refused.
pub fn discard(stream: &UnixStream) -> io::Result<()> {
    stream.shutdown(Shutdown::Write)?;
    io::copy(&mut Incoming::within(stream, TIMEOUT), &mut io::sink())?;
    Ok(())
}

/// Received data with two limits: a long pause ends it early, and a peer that
/// sends slowly but steadily cannot occupy a worker beyond the deadline.
struct Incoming<'a> {
    stream: &'a UnixStream,
    deadline: Instant,
}

impl<'a> Incoming<'a> {
    fn within(stream: &'a UnixStream, limit: Duration) -> Self {
        Self { stream, deadline: Instant::now() + limit }
    }
}

impl Read for Incoming<'_> {
    fn read(&mut self, block: &mut [u8]) -> io::Result<usize> {
        self.stream.set_read_timeout(Some(time_left(self.deadline)?.min(TIMEOUT)))?;
        self.stream.read(block)
    }
}

/// Like Python's `sendall`, the timeout covers all of `data`: a peer that reads
/// slowly but steadily cannot occupy a worker for longer.
fn send_all(mut stream: &UnixStream, mut data: &[u8]) -> io::Result<()> {
    let deadline = Instant::now() + TIMEOUT;
    while !data.is_empty() {
        stream.set_write_timeout(Some(time_left(deadline)?))?;
        match stream.write(&data[..data.len().min(CHUNK)]) {
            Ok(0) => return Err(io::ErrorKind::WriteZero.into()),
            Ok(sent) => data = &data[sent..],
            Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
            Err(error) => return Err(error),
        }
    }
    Ok(())
}

/// Never zero, which a socket timeout does not accept.
fn time_left(deadline: Instant) -> io::Result<Duration> {
    let remaining = deadline.saturating_duration_since(Instant::now());
    if remaining.is_zero() {
        return Err(io::ErrorKind::TimedOut.into());
    }
    Ok(remaining)
}
