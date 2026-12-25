// SPDX-License-Identifier: GPL-3.0-or-later
//! Bounded reads of root-owned metadata, never following an unexpected symlink.
//!
//! Checks use the opened descriptor, not a path that could change in between.
use std::fs::{self, File, Metadata};
use std::io::Read;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::path::{Component, Path};

use rustix::fs::{open, openat, Mode, OFlags};

use crate::error::{Error, Result};

/// Only root owns it, and neither its group nor others may change it.
fn is_protected(metadata: &Metadata) -> bool {
    metadata.uid() == 0 && metadata.mode() & 0o022 == 0
}

/// Open an absolute directory one component at a time.
pub fn directory(path: &Path) -> Result<File> {
    const UNSAFE: Error =
        Error::Invalid("Directories must be absolute, root-owned and not writable by others");
    let flags = OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    let mut components = path.components();
    if components.next() != Some(Component::RootDir) {
        return Err(UNSAFE);
    }
    let mut current = File::from(open("/", flags, Mode::empty())?);
    loop {
        if !is_protected(&current.metadata()?) {
            return Err(UNSAFE);
        }
        current = match components.next() {
            None => return Ok(current),
            Some(Component::Normal(name)) => {
                File::from(openat(&current, name, flags, Mode::empty())?)
            }
            Some(_) => return Err(UNSAFE),
        };
    }
}

/// `O_NONBLOCK` keeps a planted FIFO from blocking the broker.
fn regular_flags() -> OFlags {
    OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC
}

/// Read one regular file whose final component is not a symlink.
pub fn read(path: &Path, limit: usize) -> Result<Vec<u8>> {
    read_regular(File::from(open(path, regular_flags(), Mode::empty())?), limit)
}

/// Like [`read`], relative to a directory that was already checked.
pub fn read_in(directory: &File, name: &str, limit: usize) -> Result<Vec<u8>> {
    let file = File::from(openat(directory, name, regular_flags(), Mode::empty())?);
    read_regular(file, limit)
}

fn read_regular(file: File, limit: usize) -> Result<Vec<u8>> {
    let metadata = file.metadata()?;
    if !metadata.is_file() || !is_protected(&metadata) {
        return Err(Error::Invalid("Metadata must be a root-owned non-writable regular file"));
    }
    let mut content = Vec::new();
    file.take(limit as u64 + 1).read_to_end(&mut content)?;
    if content.len() > limit {
        return Err(Error::Invalid("Metadata exceeds its limit"));
    }
    Ok(content)
}

/// Identity and change times of one protected regular file.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Generation {
    device: u64,
    inode: u64,
    modified: (i64, i64),
    changed: (i64, i64),
}

impl Generation {
    pub fn of(path: &Path) -> Result<Self> {
        let metadata = fs::symlink_metadata(path)?;
        if !metadata.is_file() || !is_protected(&metadata) {
            return Err(Error::Invalid("Unsafe local account database"));
        }
        Ok(Self {
            device: metadata.dev(),
            inode: metadata.ino(),
            modified: (metadata.mtime(), metadata.mtime_nsec()),
            changed: (metadata.ctime(), metadata.ctime_nsec()),
        })
    }
}

/// The path must name root's own socket, open for every local user.
pub fn require_socket(path: &Path) -> Result<()> {
    const UNAVAILABLE: Error = Error::Invalid("Family clipboard socket is unavailable or changed");
    let (Some(parent), Some(name)) = (path.parent(), path.file_name()) else {
        return Err(UNAVAILABLE);
    };
    let flags = OFlags::PATH | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    let socket = File::from(openat(directory(parent)?, name, flags, Mode::empty())?);
    let metadata = socket.metadata()?;
    let public = metadata.mode() & 0o7777 == 0o666;
    if !metadata.file_type().is_socket() || metadata.uid() != 0 || !public {
        return Err(UNAVAILABLE);
    }
    Ok(())
}
