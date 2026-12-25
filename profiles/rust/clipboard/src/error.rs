// SPDX-License-Identifier: GPL-3.0-or-later
//! The one error type of the broker.
use std::fmt;
use std::io;

/// Neither variant carries selection bytes, request fields or account data.
#[derive(Debug)]
pub enum Error {
    /// The kernel refused an operation; this includes socket timeouts.
    Io(io::Error),
    /// Something was read successfully but is not acceptable.
    Invalid(&'static str),
}

pub type Result<T> = std::result::Result<T, Error>;

impl Error {
    pub fn is_not_found(&self) -> bool {
        matches!(self, Error::Io(error) if error.kind() == io::ErrorKind::NotFound)
    }
}

impl fmt::Display for Error {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::Io(error) => error.fmt(formatter),
            Error::Invalid(reason) => formatter.write_str(reason),
        }
    }
}

impl std::error::Error for Error {}

impl From<io::Error> for Error {
    fn from(error: io::Error) -> Self {
        Error::Io(error)
    }
}

impl From<rustix::io::Errno> for Error {
    fn from(error: rustix::io::Errno) -> Self {
        Error::Io(error.into())
    }
}
