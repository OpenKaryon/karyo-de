// SPDX-License-Identifier: GPL-3.0-or-later
//! One line of fixture input: the contents of the metadata files and the user to present.
use karyo_workspace_context::{json, Presentation, Result, Snapshot};
use std::collections::HashMap;

/// A JSON object of strings. Broken input means a broken test, so it panics.
pub struct Case {
    members: HashMap<String, Option<String>>,
}

impl Case {
    pub fn parse(line: &str) -> Self {
        let members = json::object(line).unwrap_or_else(|error| panic!("{error}: {line}"));
        Self { members }
    }

    pub fn get(&self, name: &str) -> Option<&str> {
        let text = self.members.get(name)?.as_deref();
        Some(text.unwrap_or_else(|| panic!("{name} is not a string")))
    }

    /// Presents the user. Files that the case leaves out are missing.
    pub fn presentation(&self, accounts: &str) -> Result<Presentation> {
        let snapshot = Snapshot {
            accounts: accounts.to_string(),
            ownership: self.get("ownership").unwrap_or_default().to_string(),
            names: self.get("names").unwrap_or("{}").to_string(),
        };
        let uid = self.get("uid").expect("a user ID");
        snapshot.presentation(uid.parse().expect("a numeric user ID"))
    }
}
