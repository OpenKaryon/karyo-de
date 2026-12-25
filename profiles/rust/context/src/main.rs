// SPDX-License-Identifier: GPL-3.0-or-later
//! Shows the owner and workspace of the user that runs the command.
//!
//! The output is a JSON object, or with `--prompt` the owner and the label for a shell prompt.
//! Nothing in the environment selects another user or other files.
use karyo_workspace_context::{Result, Sources};
use std::env;
use std::ffi::OsString;
use std::io::{self, Write};
use std::process::ExitCode;

fn main() -> ExitCode {
    let arguments: Vec<OsString> = env::args_os().skip(1).collect();
    let prompt = match arguments.as_slice() {
        [] => false,
        [option] if option == "--prompt" => true,
        _ => return ExitCode::from(2),
    };
    if present(prompt).is_err() {
        // Callers know this message. There is no other place to report that it cannot be written.
        let _ = writeln!(io::stderr(), "Workspace presentation is unavailable");
        return ExitCode::FAILURE;
    }
    ExitCode::SUCCESS
}

/// Writes one line about the account of the real user ID.
fn present(prompt: bool) -> Result<()> {
    let uid = rustix::process::getuid().as_raw();
    let presentation = Sources::system().read()?.presentation(uid)?;
    let line = if prompt {
        presentation.prompt()
    } else {
        presentation.json()
    };
    let mut output = io::stdout().lock();
    writeln!(output, "{line}")?;
    output.flush()?;
    Ok(())
}
