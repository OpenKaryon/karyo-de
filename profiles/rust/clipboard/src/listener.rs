// SPDX-License-Identifier: GPL-3.0-or-later
//! The fixed activation contract of `karyo-profile-clipboard.socket`.
//!
//! systemd owns the socket and passes it as descriptor 3. The broker never binds
//! an address itself and refuses every other way of being started.
use std::ffi::{OsStr, OsString};
use std::os::fd::{FromRawFd, RawFd};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::net::UnixListener;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::{env, fs, process};

use rustix::process::{getegid, geteuid, getgid, getuid};

use crate::error::{Error, Result};
use crate::sockopt::{is_listening, is_stream};
use crate::trusted;

pub const SOCKET: &str = "/run/karyo/clipboard.sock";
const DESCRIPTOR: RawFd = 3;
const UNEXPECTED: Error = Error::Invalid("Unexpected family clipboard listener");

/// The listener of this service, after every check of the contract.
pub fn activated() -> Result<UnixListener> {
    require_unprivileged()?;
    require_activation(process::id(), |name| env::var_os(name))?;
    let listener = adopt()?;
    require_listening(&listener, Path::new(SOCKET))?;
    trusted::require_socket(Path::new(SOCKET))?;
    // The accept loop blocks, whatever a changed unit sets for `NonBlocking=`.
    listener.set_nonblocking(false)?;
    Ok(listener)
}

fn require_unprivileged() -> Result<()> {
    let (uid, gid) = (getuid(), getgid());
    if uid.is_root() || uid != geteuid() || gid != getegid() {
        return Err(Error::Invalid("The family clipboard service must run without root"));
    }
    Ok(())
}

fn require_activation(pid: u32, variable: impl Fn(&str) -> Option<OsString>) -> Result<()> {
    let pid = pid.to_string();
    for (name, expected) in
        [("LISTEN_PID", pid.as_str()), ("LISTEN_FDS", "1"), ("LISTEN_FDNAMES", "clipboard")]
    {
        if variable(name).as_deref() != Some(OsStr::new(expected)) {
            return Err(Error::Invalid("The family clipboard needs its fixed systemd listener"));
        }
    }
    Ok(())
}

/// Take ownership of the one descriptor that systemd assigned to this process.
#[allow(unsafe_code)]
fn adopt() -> Result<UnixListener> {
    static ADOPTED: AtomicBool = AtomicBool::new(false);
    if ADOPTED.swap(true, Ordering::AcqRel) {
        return Err(UNEXPECTED);
    }
    // procfs lists only open descriptors and names what they refer to.
    let target = fs::read_link(format!("/proc/self/fd/{DESCRIPTOR}"))?;
    if !target.as_os_str().as_bytes().starts_with(b"socket:") {
        return Err(UNEXPECTED);
    }
    // SAFETY: LISTEN_PID and LISTEN_FDS assign this descriptor to this process,
    // procfs shows that it is still open, and ADOPTED leaves it with one owner.
    Ok(unsafe { UnixListener::from_raw_fd(DESCRIPTOR) })
}

/// Kernel properties of the descriptor, independent of the environment.
fn require_listening(listener: &UnixListener, path: &Path) -> Result<()> {
    // `local_addr` already fails for every address family other than AF_UNIX.
    let address = listener.local_addr()?;
    if address.as_pathname().map(Path::as_os_str) != Some(path.as_os_str())
        || !is_stream(listener)?
        || !is_listening(listener)?
    {
        return Err(UNEXPECTED);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use std::fs::File;
    use std::os::fd::OwnedFd;
    use std::os::unix::net::{UnixDatagram, UnixStream};

    use super::*;

    #[test]
    fn activation_variables_must_all_match() {
        let accepted = |pid: &str, count: &str, names: &str| {
            let variables = [("LISTEN_PID", pid), ("LISTEN_FDS", count), ("LISTEN_FDNAMES", names)];
            let lookup = |name: &str| {
                let found = variables.iter().find(|(key, _)| *key == name);
                found.map(|(_, value)| OsString::from(value))
            };
            require_activation(42, lookup).is_ok()
        };
        assert!(accepted("42", "1", "clipboard"));
        assert!(!accepted("43", "1", "clipboard"));
        assert!(!accepted("42", "2", "clipboard"));
        assert!(!accepted("42", "1", "clipboard:other"));
        assert!(!accepted("42", "1", ""));
        assert!(require_activation(42, |_| None).is_err());
    }

    #[test]
    fn only_the_fixed_listening_stream_socket_is_accepted() {
        let directory = env::temp_dir().join(format!("karyo-clipboard-listener-{}", process::id()));
        fs::create_dir(&directory).unwrap();
        let path = directory.join("clipboard.sock");
        let listener = UnixListener::bind(&path).unwrap();
        let accepted = require_listening(&listener, &path);
        let other_path = require_listening(&listener, &directory.join("other.sock"));

        let datagram_path = directory.join("datagram.sock");
        let datagram = OwnedFd::from(UnixDatagram::bind(&datagram_path).unwrap());
        let datagram = require_listening(&UnixListener::from(datagram), &datagram_path);

        let connected = OwnedFd::from(UnixStream::connect(&path).unwrap());
        let connected = require_listening(&UnixListener::from(connected), &path);

        let file = OwnedFd::from(File::open("/dev/null").unwrap());
        let file = require_listening(&UnixListener::from(file), &path);
        fs::remove_dir_all(&directory).unwrap();

        assert!(accepted.is_ok());
        assert!(other_path.is_err());
        assert!(datagram.is_err());
        assert!(connected.is_err());
        assert!(file.is_err());
    }
}
