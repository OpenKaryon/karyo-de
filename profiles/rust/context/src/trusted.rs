// SPDX-License-Identifier: GPL-3.0-or-later
//! Bounded reads of files that only root can change.
use crate::error::{Error, Result};
use rustix::fs::{openat, Mode, OFlags, CWD};
use rustix::io::retry_on_intr;
use std::fs::{File, Metadata};
use std::io::Read;
use std::os::fd::{AsFd, BorrowedFd};
use std::os::unix::fs::MetadataExt;
use std::path::{Component, Path};

const MAX_CONFIGURATION_BYTES: u64 = 64 * 1024;
const MAX_DATABASE_BYTES: u64 = 4 * 1024 * 1024;

const DIRECTORY: OFlags = OFlags::RDONLY
    .union(OFlags::DIRECTORY)
    .union(OFlags::NOFOLLOW)
    .union(OFlags::CLOEXEC);

/// Opening a file neither follows a final link nor waits for the writer of a FIFO.
const FILE: OFlags = OFlags::RDONLY
    .union(OFlags::NONBLOCK)
    .union(OFlags::NOFOLLOW)
    .union(OFlags::CLOEXEC);

/// Reads a configuration file. Root alone has to control every directory above it as well.
pub fn read_configuration(directory: &Path, name: &str) -> Result<String> {
    let directory = open_directory(directory)?;
    let file = open(directory.as_fd(), Path::new(name), FILE)?;
    read(file, MAX_CONFIGURATION_BYTES)
}

/// Reads an account database.
pub fn read_database(path: &Path) -> Result<String> {
    read(open(CWD, path, FILE)?, MAX_DATABASE_BYTES)
}

/// Opens a directory one component at a time, so that no link can redirect the path.
fn open_directory(path: &Path) -> Result<File> {
    if !path.is_absolute() || path.components().any(|part| part == Component::ParentDir) {
        return Err(Error::Invalid("Configuration directories must be absolute without `..`"));
    }
    let mut directory = open(CWD, Path::new("/"), DIRECTORY)?;
    protected(&directory)?;
    for part in path.components().skip(1) {
        directory = open(directory.as_fd(), part.as_ref(), DIRECTORY)?;
        protected(&directory)?;
    }
    Ok(directory)
}

fn open(directory: BorrowedFd<'_>, path: &Path, flags: OFlags) -> Result<File> {
    let descriptor = retry_on_intr(|| openat(directory, path, flags, Mode::empty()))?;
    Ok(File::from(descriptor))
}

/// The metadata of an open file or directory that nobody but root can write.
fn protected(file: &File) -> Result<Metadata> {
    let metadata = file.metadata()?;
    if metadata.uid() != 0 || metadata.mode() & 0o022 != 0 {
        return Err(Error::Invalid("Only root may own and write account metadata"));
    }
    Ok(metadata)
}

fn read(file: File, limit: u64) -> Result<String> {
    let metadata = protected(&file)?;
    if !metadata.is_file() {
        return Err(Error::Invalid("Account metadata must be a regular file"));
    }
    let mut content = Vec::new();
    // One byte more than allowed reveals a file that is too large or grows meanwhile.
    let length = file.take(limit + 1).read_to_end(&mut content)?;
    if metadata.len() > limit || length as u64 > limit {
        return Err(Error::Invalid("Account metadata exceeds its limit"));
    }
    String::from_utf8(content).map_err(|_| Error::Invalid("Account metadata is not UTF-8 text"))
}
