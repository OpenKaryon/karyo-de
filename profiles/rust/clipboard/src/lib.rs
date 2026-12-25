// SPDX-License-Identifier: GPL-3.0-or-later
//! Volatile text and PNG sharing between the accounts of one local family.
//!
//! This is the broker behind `karyo-profile-clipboard --serve`. The client in
//! `karyo_profiles.clipboard_client` uses the same wire protocol, and all profile
//! tools follow the same trust rules. Requests pass through these modules:
//!
//! * [`listener`]: checks the one socket that systemd passes to the service;
//! * [`server`]: accepts connections with a fixed number of workers;
//! * [`connection`]: identifies the peer, applies timeouts, moves frames;
//! * [`wire`]: frames, requests, selections and replies;
//! * [`broker`]: the epoch and the bounded cache behind one lock;
//! * [`families`]: from a user ID to its family, using [`trusted`] reads of
//!   [`ownership`] rules and local [`accounts`].
use std::convert::Infallible;
use std::sync::Arc;

pub mod accounts;
pub mod broker;
pub mod connection;
pub mod error;
pub mod families;
pub mod listener;
pub mod ownership;
pub mod server;
mod sockopt;
pub mod trusted;
pub mod wire;

/// Run the installed service. It only ever returns an error.
pub fn serve() -> error::Result<Infallible> {
    let listener = listener::activated()?;
    server::run(&listener, &Arc::new(broker::Broker::new(families::LocalFamilies::system())))
}
