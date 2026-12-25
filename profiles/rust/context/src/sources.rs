// SPDX-License-Identifier: GPL-3.0-or-later
//! The files that describe local accounts and their workspaces.
use crate::error::Result;
use crate::presentation::Snapshot;
use crate::trusted;
use std::path::PathBuf;

/// Where account metadata is read from.
#[derive(Clone, Debug)]
pub struct Sources {
    accounts: PathBuf,
    configuration: PathBuf,
    legacy: PathBuf,
}

impl Sources {
    /// The files of this system. The command reads no others.
    pub fn system() -> Self {
        Self::new("/etc/passwd", "/etc/karyo", "/etc/openkaryon")
    }

    /// An account database, a configuration directory and the directory that it replaced.
    pub fn new(
        accounts: impl Into<PathBuf>,
        configuration: impl Into<PathBuf>,
        legacy: impl Into<PathBuf>,
    ) -> Self {
        Self {
            accounts: accounts.into(),
            configuration: configuration.into(),
            legacy: legacy.into(),
        }
    }

    /// Reads every file once, so a presentation never mixes two states of the same file.
    pub fn read(&self) -> Result<Snapshot> {
        let accounts = trusted::read_database(&self.accounts)?;
        let ownership = self.read_configuration("desktops.conf")?;
        let names = self.read_configuration("workspace-names.json")?;
        Ok(Snapshot {
            accounts,
            ownership: ownership.unwrap_or_default(),
            names: names.unwrap_or_else(|| "{}".to_string()),
        })
    }

    /// Reads a configuration file. Its legacy version counts only if the current one is missing:
    /// a file that is unreadable, untrusted or invalid must never bring back older settings.
    fn read_configuration(&self, name: &str) -> Result<Option<String>> {
        for directory in [&self.configuration, &self.legacy] {
            match trusted::read_configuration(directory, name) {
                Err(error) if error.is_not_found() => {}
                result => return result.map(Some),
            }
        }
        Ok(None)
    }
}
