// SPDX-License-Identifier: GPL-3.0-or-later
//! Failures of reading or interpreting account metadata.
use std::{fmt, io};

/// The result of reading or interpreting account metadata.
pub type Result<T> = std::result::Result<T, Error>;

/// Why no presentation is available.
///
/// The command reports every cause alike. Only a missing file leads anywhere else, to its legacy
/// predecessor.
#[derive(Debug)]
pub enum Error {
    /// The system refused an operation on a file.
    Io(io::Error),
    /// Metadata is not trusted or breaks the named rule.
    Invalid(&'static str),
}

impl Error {
    /// Whether a file or one of its parent directories does not exist.
    pub fn is_not_found(&self) -> bool {
        matches!(self, Self::Io(error) if error.kind() == io::ErrorKind::NotFound)
    }
}

impl fmt::Display for Error {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Io(error) => fmt::Display::fmt(error, formatter),
            Self::Invalid(rule) => formatter.write_str(rule),
        }
    }
}

impl std::error::Error for Error {}

impl From<io::Error> for Error {
    fn from(error: io::Error) -> Self {
        Self::Io(error)
    }
}

impl From<rustix::io::Errno> for Error {
    fn from(error: rustix::io::Errno) -> Self {
        Self::Io(error.into())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rustix::io::Errno;

    #[test]
    fn only_a_missing_file_permits_the_legacy_predecessor() {
        assert!(Error::from(Errno::NOENT).is_not_found());
        for errno in [Errno::ACCESS, Errno::LOOP, Errno::NOTDIR, Errno::PERM] {
            assert!(!Error::from(errno).is_not_found(), "{errno}");
        }
        assert!(!Error::Invalid("untrusted").is_not_found());
    }
}
