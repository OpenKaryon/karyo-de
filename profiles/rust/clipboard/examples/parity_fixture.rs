// SPDX-License-Identifier: GPL-3.0-or-later
//! Test driver for `profiles/tests/test_rust_clipboard.py`; it is never installed.
//!
//! It runs the broker library on synthetic families, controlled through a pipe.
//! Every command and reply is a big-endian `u32` size and that many bytes. The
//! first byte of a command selects the operation, and `!` replies to an error.
#[path = "../tests/common/mod.rs"]
mod common;

use std::collections::HashMap;
use std::io::{self, Read, Write};
use std::os::unix::net::UnixListener;
use std::sync::Arc;
use std::thread;

use common::{family, Families};
use profile_clipboard_broker::accounts::Account;
use profile_clipboard_broker::broker::Broker;
use profile_clipboard_broker::error::{Error, Result};
use profile_clipboard_broker::families::{members, Family, LocalFamilies, Resolver};
use profile_clipboard_broker::ownership::Ownership;
use profile_clipboard_broker::server;

const MALFORMED: Error = Error::Invalid("Malformed fixture command");

fn main() -> io::Result<()> {
    let families = Families::default();
    let broker = Arc::new(Broker::new(families.clone()));
    let (mut input, mut output) = (io::stdin().lock(), io::stdout().lock());
    while let Some(command) = read_command(&mut input)? {
        let reply = answer(&command, &families, &broker).unwrap_or_else(|_| b"!".to_vec());
        output.write_all(&(reply.len() as u32).to_be_bytes())?;
        output.write_all(&reply)?;
        output.flush()?;
    }
    Ok(())
}

/// The next command, or `None` once the test closes the pipe.
fn read_command(input: &mut impl Read) -> io::Result<Option<Vec<u8>>> {
    let mut size = [0; 4];
    match input.read_exact(&mut size) {
        Err(error) if error.kind() == io::ErrorKind::UnexpectedEof => return Ok(None),
        result => result?,
    }
    let mut command = vec![0; u32::from_be_bytes(size) as usize];
    input.read_exact(&mut command)?;
    Ok(Some(command))
}

fn answer(command: &[u8], families: &Families, broker: &Arc<Broker<Families>>) -> Result<Vec<u8>> {
    let (operation, data) = command.split_first().ok_or(MALFORMED)?;
    match operation {
        // Metadata: the epoch or `!`, then lines of `uid name name...`.
        b'M' => {
            configure(families, text(data)?)?;
            Ok(b".".to_vec())
        }
        // Exchange: the user ID, then a request frame without its size.
        b'E' => {
            let (uid, frame) = number(data)?;
            let response = broker.exchange(uid, frame.to_vec())?;
            let mut reply = b"=".to_vec();
            reply.extend_from_slice(&response.head()[4..]);
            reply.extend_from_slice(response.body());
            Ok(reply)
        }
        // Listen on this path and serve the same broker.
        b'L' => {
            let listener = UnixListener::bind(text(data)?)?;
            let broker = Arc::clone(broker);
            thread::spawn(move || server::run(&listener, &broker));
            Ok(b".".to_vec())
        }
        // Ownership: the parsed families, one per line.
        b'O' => {
            let ownership = Ownership::parse(text(data)?)?;
            let rows = ownership.families().iter().map(|row| row.join(" ") + "\n");
            Ok(format!("={}", rows.collect::<String>()).into_bytes())
        }
        // Family from contents: user ID, size of passwd, passwd, ownership.
        b'F' => {
            let (uid, data) = number(data)?;
            let (size, data) = number(data)?;
            let (passwd, ownership) = data.split_at_checked(size as usize).ok_or(MALFORMED)?;
            let ownership = Ownership::parse(text(ownership)?)?;
            Ok(describe(members(uid, passwd, &ownership)))
        }
        // Family from real files: user ID, then three NUL-separated paths.
        b'P' => {
            let (uid, paths) = number(data)?;
            let paths: Vec<&str> = text(paths)?.split('\0').collect();
            let [passwd, current, legacy] = paths[..] else {
                return Err(MALFORMED);
            };
            Ok(describe(LocalFamilies::at(passwd, current, legacy).resolve(uid)?.1))
        }
        _ => Err(MALFORMED),
    }
}

fn configure(families: &Families, text: &str) -> Result<()> {
    let mut lines = text.lines();
    let epoch = match lines.next().ok_or(MALFORMED)? {
        "!" => None,
        number => Some(number.parse::<u64>().map_err(|_| MALFORMED)?),
    };
    let mut users = HashMap::new();
    for line in lines {
        let (uid, names) = line.split_once(' ').ok_or(MALFORMED)?;
        let uid = uid.parse::<u32>().map_err(|_| MALFORMED)?;
        let names: Vec<&str> = names.split(' ').collect();
        users.insert(uid, family(&names));
    }
    families.change(|metadata| {
        metadata.broken = epoch.is_none();
        metadata.epoch = epoch.unwrap_or(metadata.epoch);
        metadata.families = users;
    });
    Ok(())
}

fn describe(family: Option<Family>) -> Vec<u8> {
    let Some(family) = family else {
        return b"-".to_vec();
    };
    let member = |Account { name, uid, gid, home, shell }| {
        format!("{name}:{uid}:{gid}:{home}:{shell}")
    };
    let members: Vec<String> = family.into_iter().map(member).collect();
    format!("={}", members.join("\n")).into_bytes()
}

fn number(data: &[u8]) -> Result<(u32, &[u8])> {
    let (number, rest) = data.split_first_chunk().ok_or(MALFORMED)?;
    Ok((u32::from_be_bytes(*number), rest))
}

fn text(data: &[u8]) -> Result<&str> {
    std::str::from_utf8(data).map_err(|_| MALFORMED)
}
