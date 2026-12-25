// SPDX-License-Identifier: GPL-3.0-or-later
//! Display names in `workspace-names.json`.
use crate::error::{Error, Result};
use crate::{json, policy};
use std::collections::HashMap;

const MAX_NAMES: usize = 1024;

/// The display names that replace the default label of a workspace.
#[derive(Debug)]
pub struct WorkspaceNames {
    labels: HashMap<String, String>,
}

impl WorkspaceNames {
    /// Reads an object from account names to labels. Every member has to be valid.
    pub fn parse(content: &str) -> Result<Self> {
        let members = json::object(content)?;
        if members.len() > MAX_NAMES {
            return Err(Error::Invalid("Too many workspace display names"));
        }
        let mut labels = HashMap::with_capacity(members.len());
        for (name, value) in members {
            policy::check_account_name(&name)?;
            let label = value.ok_or(Error::Invalid("Desktop label must be text"))?;
            if policy::label(&label)? != label {
                return Err(Error::Invalid("Invalid workspace display name"));
            }
            labels.insert(name, label);
        }
        Ok(Self { labels })
    }

    /// The display name of a workspace, if it has one.
    pub fn label(&self, workspace: &str) -> Option<&str> {
        self.labels.get(workspace).map(String::as_str)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_listed_workspaces_have_a_display_name() {
        let names = WorkspaceNames::parse(r#"{"work": "Лаборатория", "lab": "R & D"}"#).unwrap();
        assert_eq!(names.label("work"), Some("Лаборатория"));
        assert_eq!(names.label("lab"), Some("R & D"));
        assert_eq!(names.label("main"), None);
        assert_eq!(WorkspaceNames::parse("{}").unwrap().label("work"), None);
    }

    #[test]
    fn one_invalid_member_invalidates_the_file() {
        for member in [r#""a b": "x""#, r#""lab": 1"#, r#""lab": " x""#] {
            let content = format!(r#"{{"work": "Lab", {member}}}"#);
            assert!(WorkspaceNames::parse(&content).is_err(), "{content}");
        }
        assert!(WorkspaceNames::parse("").is_err());
    }

    #[test]
    fn the_number_of_names_is_bounded() {
        let members = |count| {
            let members: Vec<String> = (0..count).map(|i| format!(r#""a{i}": "x""#)).collect();
            format!("{{{}}}", members.join(","))
        };
        assert!(WorkspaceNames::parse(&members(1024)).is_ok());
        assert!(WorkspaceNames::parse(&members(1025)).is_err());
    }
}
