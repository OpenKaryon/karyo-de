// SPDX-License-Identifier: GPL-3.0-or-later
//! How a workspace is shown to its user.
use crate::accounts::LocalAccounts;
use crate::error::Result;
use crate::json::quote;
use crate::names::WorkspaceNames;
use crate::ownership::Ownership;

/// The label of an owner's own workspace.
const HOME: &str = "Home";

/// The contents of all files that decide a presentation.
#[derive(Clone, Debug)]
pub struct Snapshot {
    /// The account database.
    pub accounts: String,
    /// The families in `desktops.conf`, empty without the file.
    pub ownership: String,
    /// The display names in `workspace-names.json`, an empty object without the file.
    pub names: String,
}

impl Snapshot {
    /// Presents the account of a real user ID.
    pub fn presentation(&self, uid: u32) -> Result<Presentation> {
        let accounts = LocalAccounts::parse(&self.accounts)?;
        let ownership = Ownership::parse(&self.ownership)?;
        let names = WorkspaceNames::parse(&self.names)?;
        let workspace = accounts.by_uid(uid)?;
        let owner = accounts.account(ownership.owner(workspace.name))?;
        // The default has to be valid even if a display name replaces it.
        let default = if owner.name == workspace.name {
            HOME
        } else {
            workspace.caption()?
        };
        let label = names.label(workspace.name).unwrap_or(default);
        Ok(Presentation {
            owner: owner.name.to_string(),
            workspace: workspace.name.to_string(),
            label: label.to_string(),
            home: workspace.home.to_string(),
        })
    }
}

/// The owner and workspace of one account.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Presentation {
    /// The login name of the family's main account.
    pub owner: String,
    /// The login name of the presented account.
    pub workspace: String,
    /// The label to show for the workspace.
    pub label: String,
    /// The home directory of the presented account.
    pub home: String,
}

impl Presentation {
    /// The owner and the label, separated by a tab that neither can contain.
    pub fn prompt(&self) -> String {
        format!("{}\t{}", self.owner, self.label)
    }

    /// An object with every field on one line.
    pub fn json(&self) -> String {
        let members = [
            ("owner", &self.owner),
            ("workspace", &self.workspace),
            ("label", &self.label),
            ("home", &self.home),
        ];
        let members = members.map(|(name, value)| format!("{}: {}", quote(name), quote(value)));
        format!("{{{}}}", members.join(", "))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ACCOUNTS: &str =
        "main:x:1000:1000:Main:/home/main:/bin/sh\nwork:x:1001:1001:Work:/home/work:/bin/sh\n";

    fn snapshot() -> Snapshot {
        Snapshot {
            accounts: ACCOUNTS.into(),
            ownership: "main work\n".into(),
            names: "{}".into(),
        }
    }

    #[test]
    fn an_owner_is_home_and_a_child_has_its_own_name() {
        let main = snapshot().presentation(1000).unwrap();
        assert_eq!(main.prompt(), "main\tHome");
        let work = snapshot().presentation(1001).unwrap();
        assert_eq!(work.prompt(), "main\tWork");
        assert_eq!(
            work.json(),
            r#"{"owner": "main", "workspace": "work", "label": "Work", "home": "/home/work"}"#
        );
    }

    #[test]
    fn a_display_name_replaces_the_label_but_not_a_broken_default() {
        let mut snapshot = snapshot();
        snapshot.names = r#"{"work": "Лаб"}"#.into();
        assert_eq!(snapshot.presentation(1001).unwrap().prompt(), "main\tЛаб");
        snapshot.accounts = snapshot.accounts.replace("Work", "Wo\trk");
        assert!(snapshot.presentation(1001).is_err());
        assert!(snapshot.presentation(1000).is_ok());
    }

    #[test]
    fn the_owner_needs_an_account_but_other_members_do_not() {
        let mut snapshot = snapshot();
        snapshot.ownership = "main work gone\n".into();
        assert!(snapshot.presentation(1001).is_ok());
        snapshot.ownership = "gone work\n".into();
        assert!(snapshot.presentation(1001).is_err());
        assert!(snapshot.presentation(1000).is_ok());
    }
}
