// SPDX-License-Identifier: GPL-3.0-or-later
//! Waiting for a socket with either rustix 0.38 or rustix 1.
//!
//! Both have the same `poll` except for the type of its timeout. The compiler
//! selects the matching [`Timeout`] from the signature of the installed version.

use std::os::fd::AsFd;
use std::time::Duration;

use rustix::event::{poll, PollFd, PollFlags};
use rustix::io::{self, Errno};
use rustix::time::Timespec;

/// The timeout argument of `poll`, chosen from two forms of the same limit.
trait Timeout<'a> {
    fn choose(milliseconds: i32, time: Option<&'a Timespec>) -> Self;
}

/// rustix 0.38, where -1 waits without a limit.
impl<'a> Timeout<'a> for i32 {
    fn choose(milliseconds: i32, _time: Option<&'a Timespec>) -> Self {
        milliseconds
    }
}

/// rustix 1, where `None` waits without a limit.
impl<'a> Timeout<'a> for Option<&'a Timespec> {
    fn choose(_milliseconds: i32, time: Option<&'a Timespec>) -> Self {
        time
    }
}

/// Sleep until the socket is readable or `limit` has passed. A signal can end
/// the wait early, so callers have to look at the socket and the clock again.
pub fn readable(socket: &impl AsFd, limit: Option<Duration>) -> io::Result<()> {
    // Round up instead of spinning through the last fraction.
    let milliseconds = limit.map_or(-1, |limit| {
        i32::try_from(limit.as_millis() + 1).unwrap_or(i32::MAX)
    });
    // The integer types of the fields depend on the version and the platform.
    let time = limit.map(|limit| Timespec {
        tv_sec: limit.as_secs() as _,
        tv_nsec: limit.subsec_nanos() as _,
    });
    let mut sockets = [PollFd::new(socket, PollFlags::IN)];
    match poll(&mut sockets, Timeout::choose(milliseconds, time.as_ref())) {
        Ok(_) | Err(Errno::INTR) => Ok(()),
        Err(error) => Err(error),
    }
}

#[cfg(test)]
mod tests {
    use std::io::Write;
    use std::os::unix::net::UnixStream;
    use std::time::Instant;

    use super::*;

    #[test]
    fn an_idle_socket_waits_for_the_whole_limit() {
        let (socket, _peer) = UnixStream::pair().unwrap();
        for limit in [Duration::from_micros(1500), Duration::from_millis(50)] {
            let begin = Instant::now();
            let mut waits = 0;
            while begin.elapsed() < limit {
                readable(&socket, Some(limit - begin.elapsed().min(limit))).unwrap();
                waits += 1;
            }
            // One wait is enough. The others allow for signals.
            assert!(waits < 10, "{waits} waits for {limit:?}");
        }
    }

    #[test]
    fn a_readable_socket_ends_the_wait() {
        let (socket, mut peer) = UnixStream::pair().unwrap();
        peer.write_all(b"event").unwrap();
        let begin = Instant::now();
        readable(&socket, Some(Duration::from_secs(60))).unwrap();
        readable(&socket, None).unwrap();
        assert!(begin.elapsed() < Duration::from_secs(30));
    }
}
