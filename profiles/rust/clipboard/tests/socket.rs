// SPDX-License-Identifier: GPL-3.0-or-later
//! The accept loop, peer credentials, frames and timeouts on a private socket.
mod common;

use std::fs;
use std::io::{ErrorKind, Read, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use common::{family, request, Families, PNG, TEXT};
use profile_clipboard_broker::broker::Broker;
use profile_clipboard_broker::connection;
use profile_clipboard_broker::error::Result;
use profile_clipboard_broker::families::{Family, Resolver};
use profile_clipboard_broker::server::{self, WORKERS};
use profile_clipboard_broker::wire::{read_frame, Response, FRAME_LIMIT, HEADER, LIMIT, ZERO};

/// A served socket. Its thread ends with the test process.
struct Service {
    directory: PathBuf,
    families: Families,
}

impl Service {
    /// Only the real user ID of this test process belongs to a family.
    fn start() -> Self {
        static NEXT: AtomicU32 = AtomicU32::new(0);
        let number = NEXT.fetch_add(1, Ordering::Relaxed);
        let name = format!("karyo-clipboard-{}-{number}", std::process::id());
        let directory = std::env::temp_dir().join(name);
        fs::create_dir(&directory).unwrap();
        let listener = UnixListener::bind(directory.join("socket")).unwrap();

        let families = Families::default();
        let uid = rustix::process::getuid().as_raw();
        families.change(|metadata| metadata.families.insert(uid, family(&["test", "child"])));
        let broker = Arc::new(Broker::new(families.clone()));
        thread::spawn(move || server::run(&listener, &broker));
        Self { directory, families }
    }

    fn connect(&self) -> UnixStream {
        let stream = UnixStream::connect(self.directory.join("socket")).unwrap();
        stream.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
        stream
    }

    fn exchange(&self, operation: u8, value: &[u8]) -> Vec<u8> {
        let mut stream = self.connect();
        stream.write_all(&framed(&request(operation, &ZERO, value))).unwrap();
        read_frame(&stream).unwrap()
    }

    /// The reply to `G` as soon as a worker is free. Until then the broker closes
    /// every connection, because it has no queue.
    fn state_once_free(&self) -> Vec<u8> {
        let deadline = Instant::now() + Duration::from_secs(5);
        loop {
            let mut stream = self.connect();
            let sent = stream.write_all(&framed(&request(b'G', &ZERO, b"")));
            if let (Ok(()), Ok(reply)) = (sent, read_frame(&stream)) {
                return reply;
            }
            assert!(Instant::now() < deadline, "no worker became free");
            thread::sleep(Duration::from_millis(20));
        }
    }
}

impl Drop for Service {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.directory);
    }
}

fn framed(frame: &[u8]) -> Vec<u8> {
    [&(frame.len() as u32).to_be_bytes()[..], frame].concat()
}

/// A selection of the maximum size, which no socket buffer holds completely.
fn largest() -> Vec<u8> {
    let mut value = b"image/png\0".to_vec();
    value.resize(value.len() + LIMIT, 7);
    value
}

/// Everything until the broker closes the connection. Closing with unread data
/// is reported as a reset, which carries no reply either.
fn remaining(mut stream: &UnixStream) -> Vec<u8> {
    let mut data = Vec::new();
    match stream.read_to_end(&mut data) {
        Err(error) if error.kind() != ErrorKind::ConnectionReset => panic!("{error}"),
        _ => data,
    }
}

#[test]
fn a_member_exchanges_exact_binary_frames() {
    let service = Service::start();
    assert_eq!(service.exchange(b'G', b"")[..2], [1, b'Z']);
    let reply = service.exchange(b'U', PNG);
    assert_eq!(reply[..2], [1, b'D']);
    assert_eq!(&reply[HEADER..], PNG);
    assert_eq!(service.exchange(b'G', b""), reply);

    let largest = largest();
    assert!(service.exchange(b'U', &largest)[HEADER..] == largest);
}

#[test]
fn an_outsider_is_refused_before_it_sends_anything() {
    let service = Service::start();
    service.families.change(|metadata| metadata.families.clear());
    let stream = service.connect();
    let reply = read_frame(&stream).unwrap();
    assert_eq!(reply[..2], [1, b'E']);
    assert_eq!(reply[2..], ZERO);
    assert!(remaining(&stream).is_empty());
}

#[test]
fn refused_outsiders_can_finish_sending_without_occupying_a_worker() {
    let service = Service::start();
    let members = service.families.change(|metadata| std::mem::take(&mut metadata.families));
    let refused: Vec<_> = (0..2 * WORKERS)
        .map(|_| {
            let stream = service.connect();
            assert_eq!(read_frame(&stream).unwrap()[1], b'E');
            stream
        })
        .collect();
    // Clients send first and read later, so this must not be a broken pipe.
    (&refused[0]).write_all(&framed(&request(b'G', &ZERO, b""))).unwrap();

    service.families.change(|metadata| metadata.families = members);
    assert_eq!(service.exchange(b'G', b"")[1], b'Z');
}

/// Shares only at the first check, like an account that loses its family while
/// it is still sending.
#[derive(Default)]
struct OnlyOnce(AtomicBool);

impl Resolver for OnlyOnce {
    type Epoch = ();

    fn resolve(&self, _uid: u32) -> Result<((), Option<Family>)> {
        let first = !self.0.swap(true, Ordering::AcqRel);
        Ok(((), first.then(|| family(&["test", "child"]))))
    }
}

#[test]
fn membership_is_checked_again_once_the_request_is_complete() {
    let (mut client, server) = UnixStream::pair().unwrap();
    client.write_all(&framed(&request(b'U', &ZERO, TEXT))).unwrap();
    let response = connection::serve(&server, &Broker::new(OnlyOnce::default())).unwrap();
    assert_eq!(response, Response::Excluded);
    assert_eq!(read_frame(&client).unwrap()[1], b'E');
}

#[test]
fn invalid_frames_are_closed_without_a_reply() {
    let service = Service::start();
    let update = framed(&request(b'U', &ZERO, PNG));
    for invalid in [
        vec![0],
        ((HEADER - 1) as u32).to_be_bytes().to_vec(),
        ((FRAME_LIMIT + 1) as u32).to_be_bytes().to_vec(),
        framed(&request(b'X', &ZERO, b"")),
        framed(&request(b'G', &ZERO, b""))[..20].to_vec(),
        // Interrupted one byte before the end of its content.
        update[..update.len() - 1].to_vec(),
    ] {
        let mut stream = service.connect();
        stream.write_all(&invalid).unwrap();
        stream.shutdown(std::net::Shutdown::Write).unwrap();
        assert!(remaining(&stream).is_empty(), "{invalid:?}");
    }
    // None of them kept a worker or changed the state.
    assert_eq!(service.state_once_free()[1], b'Z');
}

#[test]
fn readers_that_hang_up_release_their_workers_at_once() {
    let service = Service::start();
    let current = service.exchange(b'U', &largest());
    let started = Instant::now();
    let mut interrupted = 0;
    while interrupted < 2 * WORKERS {
        // A worker that waited for its timeout instead would need longer.
        assert!(started.elapsed() < Duration::from_millis(1500), "a worker was not released");
        let mut stream = service.connect();
        let sent = stream.write_all(&framed(&request(b'G', &ZERO, b"")));
        // Count only replies that began: a busy broker closes the connection.
        if sent.is_ok() && stream.read(&mut [0; 64]).is_ok_and(|size| size > 0) {
            interrupted += 1;
        }
    }
    assert!(service.state_once_free() == current);
}

#[test]
fn a_busy_broker_closes_extra_connections_and_recovers() {
    let service = Service::start();
    let idle: Vec<_> = (0..WORKERS).map(|_| service.connect()).collect();
    let started = Instant::now();
    assert!(remaining(&service.connect()).is_empty());
    assert!(started.elapsed() < Duration::from_millis(1500), "the extra connection was queued");

    drop(idle);
    assert_eq!(service.state_once_free()[1], b'Z');
}

#[test]
fn a_stalled_request_times_out() {
    let service = Service::start();
    let mut stream = service.connect();
    let started = Instant::now();
    stream.write_all(&framed(&request(b'G', &ZERO, b""))[..20]).unwrap();
    assert!(remaining(&stream).is_empty());
    let elapsed = started.elapsed();
    assert!(elapsed > Duration::from_millis(1500) && elapsed < Duration::from_secs(5));
}

#[test]
fn a_slow_sender_cannot_extend_the_request_timeout() {
    let service = Service::start();
    let mut stream = service.connect();
    let started = Instant::now();
    stream.write_all(&(FRAME_LIMIT as u32).to_be_bytes()).unwrap();
    // No pause is long enough to end the request by itself.
    while stream.write_all(&[1]).is_ok() {
        assert!(started.elapsed() < Duration::from_secs(10), "the request was not cut off");
        thread::sleep(Duration::from_millis(500));
    }
    // An ordinary client can need up to five seconds.
    assert!(started.elapsed() > Duration::from_secs(5));
}

#[test]
fn a_slow_reader_cannot_extend_the_reply_timeout() {
    let service = Service::start();
    service.exchange(b'U', &largest());

    let mut stream = service.connect();
    stream.write_all(&framed(&request(b'G', &ZERO, b""))).unwrap();
    // This rate would need more than 20 seconds for the whole reply.
    let started = Instant::now();
    let (mut received, mut block) = (0, vec![0; 64 * 1024]);
    loop {
        match stream.read(&mut block) {
            Ok(0) | Err(_) => break,
            Ok(size) => received += size,
        }
        thread::sleep(Duration::from_millis(200));
    }
    assert!(received < LIMIT, "the reply was not cut off");
    assert!(started.elapsed() < Duration::from_secs(10));
}
