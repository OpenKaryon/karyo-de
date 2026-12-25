// SPDX-License-Identifier: GPL-3.0-or-later
//! Socket options under the names of both rustix 0.38 and rustix 1.
//!
//! Version 1 renamed `get_socket_type` to `socket_type`, and the others alike. Cargo
//! does not tell a crate which version it got, so each function below asks for both
//! names. Its glob import provides the one that exists and hides the function of the
//! same name in this module, which only stands in for the missing one.
use std::os::fd::{AsFd, BorrowedFd};

use rustix::io::{Errno, Result};
use rustix::net::SocketType;

/// The user ID that the kernel recorded for the peer.
pub fn peer_uid(socket: impl AsFd) -> Result<u32> {
    use rustix::net::sockopt::*;
    let socket = socket.as_fd();
    let peer = either(get_socket_peercred(socket), || socket_peercred(socket))?;
    Ok(peer.uid.as_raw())
}

pub fn is_stream(socket: impl AsFd) -> Result<bool> {
    use rustix::net::sockopt::*;
    let socket = socket.as_fd();
    let kind = either(get_socket_type(socket), || socket_type(socket))?;
    Ok(kind == SocketType::STREAM)
}

pub fn is_listening(socket: impl AsFd) -> Result<bool> {
    use rustix::net::sockopt::*;
    let socket = socket.as_fd();
    either(get_socket_acceptconn(socket), || socket_acceptconn(socket))
}

/// What a stand-in returns. If the kernel ever did, the other name is a stand-in and
/// returns it again, so no failure is hidden.
const MISSING: Errno = Errno::NOSYS;

fn either<T>(old: Result<T>, new: impl FnOnce() -> Result<T>) -> Result<T> {
    match old {
        Err(MISSING) => new(),
        result => result,
    }
}

/// Stand-ins, of which each version of rustix leaves one half unused.
macro_rules! stand_ins {
    ($($name:ident)*) => {$(
        #[allow(dead_code)]
        fn $name<T>(_: BorrowedFd<'_>) -> Result<T> {
            Err(MISSING)
        }
    )*};
}
stand_ins! {
    get_socket_peercred get_socket_type get_socket_acceptconn
    socket_peercred socket_type socket_acceptconn
}

#[cfg(test)]
mod tests {
    use std::fs::File;
    use std::os::unix::net::UnixStream;

    use super::*;

    #[test]
    fn options_come_from_the_kernel() {
        let (socket, _peer) = UnixStream::pair().unwrap();
        assert_eq!(peer_uid(&socket), Ok(rustix::process::geteuid().as_raw()));
        assert_eq!(is_stream(&socket), Ok(true));
        assert_eq!(is_listening(&socket), Ok(false));
    }

    #[test]
    fn failures_of_the_kernel_are_kept() {
        let file = File::open("/dev/null").unwrap();
        assert_eq!(peer_uid(&file), Err(Errno::NOTSOCK));
        assert_eq!(is_stream(&file), Err(Errno::NOTSOCK));
        assert_eq!(is_listening(&file), Err(Errno::NOTSOCK));
    }
}
