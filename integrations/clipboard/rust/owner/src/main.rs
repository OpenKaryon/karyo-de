// SPDX-License-Identifier: GPL-3.0-or-later
//! Serve one text, file list or PNG image as the X11 CLIPBOARD selection.
//!
//! `karyo_xclipboard/bridge.py` starts one process for each value that it
//! copies to X11. open-vm-tools compares the times of CLIPBOARD and PRIMARY
//! before choosing what to send to the host, so the owner answers TIMESTAMP
//! and never touches PRIMARY. The bridge also asks it for the time of PRIMARY.
//!
//! Messages name the failure only. They never contain clipboard contents.
#![forbid(unsafe_code)]

mod display;
mod owner;
mod payload;
mod primary;
mod selection;
mod transfers;
mod wait;

use std::env;
use std::error::Error;
use std::ffi::OsString;
use std::fs::File;
use std::io::{self, Write};
use std::process::ExitCode;

use display::Display;
use owner::Owner;
use payload::{Kind, Payload};

/// Exit status for unknown arguments and unacceptable values.
const REJECTED: u8 = 2;

fn main() -> ExitCode {
    let arguments: Vec<OsString> = env::args_os().skip(1).collect();
    match run(&arguments) {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::from(REJECTED),
        Err(error) => {
            // The status matters more than a message nobody may be reading.
            let _ = writeln!(io::stderr(), "karyo-xclipboard-owner: {error}");
            ExitCode::FAILURE
        }
    }
}

/// `false` means the request was rejected without contacting the X server.
fn run(arguments: &[OsString]) -> Result<bool, Box<dyn Error>> {
    let [argument] = arguments else {
        return Ok(false);
    };
    if argument == "--primary-timestamp" {
        let time = primary::timestamp(&Display::open()?)?;
        writeln!(io::stdout(), "{time}")?;
        return Ok(true);
    }
    let Some(kind) = Kind::from_mime(argument) else {
        return Ok(false);
    };
    let Some(payload) = Payload::read(kind, io::stdin().lock())? else {
        return Ok(false);
    };
    let owner = Owner::acquire(Display::open()?, payload)?;
    announce(&owner)?;
    owner.run()?;
    Ok(true)
}

/// Tell the bridge which window owns the clipboard and since when. Replacing
/// stdout then ends its pipe while this process goes on.
fn announce(owner: &Owner) -> io::Result<()> {
    let mut output = io::stdout().lock();
    writeln!(output, "READY {} {}", owner.window, owner.timestamp)?;
    output.flush()?;
    let null = File::options().write(true).open("/dev/null")?;
    rustix::stdio::dup2_stdout(null)?;
    Ok(())
}
