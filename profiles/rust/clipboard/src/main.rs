// SPDX-License-Identifier: GPL-3.0-or-later
//! `profile-clipboard-broker --serve`, started through karyo-profile-clipboard.
use std::ffi::OsString;
use std::process::ExitCode;

fn main() -> ExitCode {
    let arguments: Vec<OsString> = std::env::args_os().skip(1).collect();
    if arguments != ["--serve"] {
        eprintln!("Usage: karyo-profile-clipboard --serve");
        return ExitCode::from(2);
    }
    let Err(error) = profile_clipboard_broker::serve();
    eprintln!("karyo-profile-clipboard: fixed unprivileged listener is unavailable: {error}");
    ExitCode::FAILURE
}
