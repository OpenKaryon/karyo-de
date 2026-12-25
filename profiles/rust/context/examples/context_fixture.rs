// SPDX-License-Identifier: GPL-3.0-or-later
//! Runs the library on fixtures for `profiles/tests/test_rust_context*.py`.
//!
//! This is a test tool and never installed. The command itself has no option, variable or build
//! setting that selects another user or other files.
//!
//! * `context_fixture text` reads one case per line, a JSON object with the contents of the files.
//! * `context_fixture files ACCOUNTS CONFIGURATION LEGACY UID` reads the files themselves.
//! * `context_fixture characters` lists the members of every character class.
//!
//! Each presentation is its JSON line and its prompt line, both of them empty if there is none.
use karyo_workspace_context::{text, unicode, Presentation, Result, Sources};
use std::{env, io};

#[path = "../tests/case/mod.rs"]
mod case;

use case::Case;

fn main() {
    let arguments: Vec<String> = env::args().skip(1).collect();
    let arguments: Vec<&str> = arguments.iter().map(String::as_str).collect();
    match arguments[..] {
        ["text"] => {
            for line in io::stdin().lines() {
                let case = Case::parse(&line.expect("readable input"));
                show(case.presentation(case.get("accounts").expect("accounts")));
            }
        }
        ["files", accounts, configuration, legacy, uid] => {
            let uid = uid.parse().expect("a numeric user ID");
            let snapshot = Sources::new(accounts, configuration, legacy).read();
            show(snapshot.and_then(|snapshot| snapshot.presentation(uid)));
        }
        ["characters"] => {
            list("visible", unicode::is_visible);
            list("space", text::is_space);
            list("break", text::is_line_break);
            for value in 0..10 {
                let name = format!("digit-{value}");
                list(&name, |c| unicode::decimal_digit(c) == Some(value));
            }
        }
        _ => panic!("unknown arguments: {arguments:?}"),
    }
}

fn show(presentation: Result<Presentation>) {
    match presentation {
        Ok(presentation) => println!("{}\n{}", presentation.json(), presentation.prompt()),
        Err(_) => println!("\n"),
    }
}

/// Prints a class name and the hexadecimal code points of its members on one line.
fn list(name: &str, contains: impl Fn(char) -> bool) {
    let members = ('\0'..=char::MAX).filter(|&c| contains(c));
    let codes: Vec<String> = members.map(|c| format!("{:x}", u32::from(c))).collect();
    println!("{name} {}", codes.join(" "));
}
