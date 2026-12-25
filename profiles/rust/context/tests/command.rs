// SPDX-License-Identifier: GPL-3.0-or-later
//! The command with the accounts and metadata of the system that runs the tests.
//! `profiles/tests/test_rust_context_command.py` compares it with the Python metadata helpers.
use karyo_workspace_context::json;
use std::fs::OpenOptions;
use std::process::Command;

const UNAVAILABLE: &str = "Workspace presentation is unavailable\n";

const FORMATS: [&[&str]; 2] = [&[], &["--prompt"]];

fn command(arguments: &[&str]) -> Command {
    let mut command = Command::new(env!("CARGO_BIN_EXE_karyo-workspace-context"));
    command.args(arguments);
    command
}

/// The exit status, standard output and standard error of a command.
fn run(command: &mut Command) -> (Option<i32>, String, String) {
    let output = command.output().unwrap();
    let text = |bytes| String::from_utf8(bytes).unwrap();
    let code = output.status.code();
    (code, text(output.stdout), text(output.stderr))
}

#[test]
fn other_arguments_fail_without_output() {
    let refused: [&[&str]; 6] = [
        &["--help"],
        &["--json"],
        &["--prompt="],
        &["--prompt", "--prompt"],
        &["--", "--prompt"],
        &[""],
    ];
    for arguments in refused {
        let (code, output, errors) = run(&mut command(arguments));
        assert_eq!(code, Some(2), "{arguments:?}");
        assert_eq!(output + &errors, "", "{arguments:?}");
    }
}

#[test]
fn both_formats_present_the_same_account() {
    let [object, prompt] = FORMATS.map(|arguments| run(&mut command(arguments)));
    if object.0 != Some(0) {
        // Root and other system accounts have no workspace.
        assert_eq!(object, (Some(1), String::new(), UNAVAILABLE.to_string()));
        assert_eq!(prompt, object);
        return;
    }
    let (_, object, errors) = object;
    assert_eq!(errors, "");
    assert!(object.ends_with("\"}\n") && object.lines().count() == 1);
    let members = json::object(&object).unwrap();
    let text = |name: &str| members[name].as_deref().expect("text");
    let line = format!("{}\t{}\n", text("owner"), text("label"));
    assert_eq!(prompt, (Some(0), line, String::new()));
}

#[test]
fn the_environment_selects_nothing() {
    for arguments in FORMATS {
        let expected = run(&mut command(arguments));
        let mut isolated = command(arguments);
        isolated.env_clear();
        assert_eq!(run(&mut isolated), expected);
        for name in ["USER", "LOGNAME", "HOME", "SUDO_UID", "PKEXEC_UID"] {
            isolated.env(name, "0");
        }
        assert_eq!(run(&mut isolated), expected);
    }
}

#[test]
fn a_presentation_that_cannot_be_written_is_a_failure() {
    for arguments in FORMATS {
        let full = OpenOptions::new().write(true).open("/dev/full").unwrap();
        let result = run(command(arguments).stdout(full));
        assert_eq!(result, (Some(1), String::new(), UNAVAILABLE.to_string()));
    }
}
