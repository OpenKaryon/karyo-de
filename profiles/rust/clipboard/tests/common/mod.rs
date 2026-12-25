// SPDX-License-Identifier: GPL-3.0-or-later
//! Synthetic families shared by the integration tests and the parity fixture.
#![allow(dead_code)] // Every test program uses its own subset.
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

use profile_clipboard_broker::accounts::Account;
use profile_clipboard_broker::error::{Error, Result};
use profile_clipboard_broker::families::{Family, Resolver};
use profile_clipboard_broker::wire::Revision;

pub const TEXT: &[u8] = "text/plain;charset=utf-8\0Hello\nПривет".as_bytes();
pub const PNG: &[u8] = b"image/png\0\x89PNG\r\n\x1a\n\0\x01\xfe\xff";

#[derive(Default)]
pub struct Metadata {
    pub epoch: u64,
    pub families: HashMap<u32, Family>,
    /// Simulates metadata that can no longer be trusted.
    pub broken: bool,
}

/// Clones refer to the same metadata, so a test can change it while it is used.
#[derive(Clone, Default)]
pub struct Families(Arc<Mutex<Metadata>>);

impl Families {
    /// `home` and `work` share, and so do `other` and `child`.
    pub fn example() -> Self {
        let families = Self::default();
        families.change(|metadata| {
            metadata.families.insert(1001, family(&["home", "work"]));
            metadata.families.insert(1002, family(&["home", "work"]));
            metadata.families.insert(1003, family(&["other", "child"]));
        });
        families
    }

    pub fn change<T>(&self, change: impl FnOnce(&mut Metadata) -> T) -> T {
        change(&mut self.0.lock().unwrap())
    }
}

impl Resolver for Families {
    type Epoch = u64;

    fn resolve(&self, uid: u32) -> Result<(u64, Option<Family>)> {
        self.change(|metadata| {
            if metadata.broken {
                return Err(Error::Invalid("Synthetic metadata failure"));
            }
            Ok((metadata.epoch, metadata.families.get(&uid).cloned()))
        })
    }
}

pub fn family(names: &[&str]) -> Family {
    let member = |name: &&str| Account {
        name: (*name).to_owned(),
        uid: 0,
        gid: 0,
        home: String::new(),
        shell: String::new(),
    };
    names.iter().map(member).collect()
}

pub fn request(operation: u8, known: &Revision, value: &[u8]) -> Vec<u8> {
    [&[1, operation][..], &known[..], value].concat()
}
