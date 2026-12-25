// SPDX-License-Identifier: GPL-3.0-or-later
//! The accept loop with a fixed number of concurrent requests and no queue.
use std::convert::Infallible;
use std::io;
use std::os::unix::net::{UnixListener, UnixStream};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use rustix::io::Errno;

use crate::broker::Broker;
use crate::connection;
use crate::error::Result;
use crate::families::Resolver;
use crate::wire::Response;

/// Requests that are served at once. As many refused peers may still hang up.
pub const WORKERS: usize = 4;
/// Pause while the system is short of descriptors or memory.
const RETRY_DELAY: Duration = Duration::from_millis(100);

/// Serve until the listener itself fails; there is no other way to return.
pub fn run<R: Resolver>(listener: &UnixListener, broker: &Arc<Broker<R>>) -> Result<Infallible> {
    let requests = Arc::new(AtomicUsize::new(WORKERS));
    let refusals = Arc::new(AtomicUsize::new(WORKERS));
    loop {
        match listener.accept() {
            // A busy broker closes the connection, and the client tries again.
            Ok((stream, _)) => {
                if let Some(slot) = Slot::acquire(&requests) {
                    start(stream, slot, Arc::clone(&refusals), Arc::clone(broker));
                }
            }
            Err(error) if is_transient(&error) => thread::sleep(RETRY_DELAY),
            Err(error) => return Err(error.into()),
        }
    }
}

fn start<R: Resolver>(
    stream: UnixStream,
    mut slot: Slot,
    refusals: Arc<AtomicUsize>,
    broker: Arc<Broker<R>>,
) {
    let worker = move || {
        // The peer notices a failure; nothing about it belongs in the journal.
        if matches!(connection::serve(&stream, &broker), Ok(Response::Excluded)) {
            // Outsiders hang up in slots of their own and never delay a family.
            if let Some(refusal) = Slot::acquire(&refusals) {
                slot = refusal;
                let _ = connection::discard(&stream);
            }
        }
        // Close first, so that a free slot always means a finished connection.
        drop(stream);
        drop(slot);
    };
    if let Err(error) = thread::Builder::new().name("clipboard".to_owned()).spawn(worker) {
        eprintln!("karyo-profile-clipboard: cannot start a worker: {error}");
    }
}

/// One of a fixed number. Dropping it, even in a panic, makes it free again.
struct Slot(Arc<AtomicUsize>);

impl Slot {
    fn acquire(free: &Arc<AtomicUsize>) -> Option<Self> {
        free.fetch_update(Ordering::AcqRel, Ordering::Acquire, |count| count.checked_sub(1)).ok()?;
        Some(Self(Arc::clone(free)))
    }
}

impl Drop for Slot {
    fn drop(&mut self) {
        self.0.fetch_add(1, Ordering::AcqRel);
    }
}

/// Failures of a single connection or of temporarily exhausted resources.
fn is_transient(error: &io::Error) -> bool {
    matches!(
        Errno::from_io_error(error),
        Some(
            Errno::CONNABORTED
                | Errno::INTR
                | Errno::MFILE
                | Errno::NFILE
                | Errno::NOBUFS
                | Errno::NOMEM
        )
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn slots_are_limited_and_return_when_dropped() {
        let free = Arc::new(AtomicUsize::new(2));
        let first = Slot::acquire(&free).unwrap();
        let second = Slot::acquire(&free).unwrap();
        assert!(Slot::acquire(&free).is_none());
        drop(first);
        let third = Slot::acquire(&free).unwrap();
        assert!(Slot::acquire(&free).is_none());
        drop((second, third));
        assert_eq!(free.load(Ordering::Acquire), 2);
    }

    #[test]
    fn a_broken_listener_is_not_retried() {
        assert!(is_transient(&Errno::MFILE.into()));
        assert!(!is_transient(&Errno::BADF.into()));
        assert!(!is_transient(&Errno::INVAL.into()));
        assert!(!is_transient(&io::ErrorKind::WouldBlock.into()));
    }
}
