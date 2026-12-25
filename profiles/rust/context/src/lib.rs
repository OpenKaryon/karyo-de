// SPDX-License-Identifier: GPL-3.0-or-later
//! Read-only presentation of a local account's owner and workspace.
//!
//! [`Sources`] reads the metadata files and [`Snapshot::presentation`] interprets their contents
//! without touching the system again. Fixtures therefore run the same code as the command, which
//! itself only knows [`Sources::system`].
//!
//! The metadata helpers in `profiles/karyo_profiles` read the same files for all other tools and
//! are the reference for their meaning.

mod accounts;
mod error;
pub mod json;
mod names;
mod ownership;
mod policy;
mod presentation;
mod sources;
pub mod text;
mod trusted;
pub mod unicode;

pub use error::{Error, Result};
pub use presentation::{Presentation, Snapshot};
pub use sources::Sources;
