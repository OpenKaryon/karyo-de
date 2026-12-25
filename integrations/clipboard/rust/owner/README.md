# Native X11 clipboard owner

`karyo-xclipboard-owner` serves one value as the X11 CLIPBOARD selection. The
bridge in `karyo_xclipboard/bridge.py` starts it for every value that it copies
to X11. It is the only owner of this component, and it is separate from the
profile clipboard broker.

## Interface

| Argument | Standard input | Standard output |
| --- | --- | --- |
| `text/plain;charset=utf-8` | text, at most 1 MiB | `READY <window> <timestamp>` |
| `text/uri-list` | file URLs, at most 1 MiB | `READY <window> <timestamp>` |
| `image/png` | an image, at most 32 MiB | `READY <window> <timestamp>` |
| `--primary-timestamp` | not read | `<timestamp>` |

`READY` means that the program has taken CLIPBOARD. It then closes the output
pipe and answers requests until another client takes CLIPBOARD and the running
transfers have ended. `--primary-timestamp` prints when PRIMARY was taken, or 0
without an owner that tells its time. It changes nothing.

Status 2 means that the argument or the value was not accepted, and status 1 any
other failure. Messages never contain clipboard contents. `DISPLAY` and
`XAUTHORITY` select the X server, as for every X11 client. There are no other
settings.

## Build

`cmake/XClipboard.cmake` builds the crate for the complete desktop and for the
standalone project in `integrations/clipboard`. On Debian 13 and Ubuntu 26.04 it
needs:

```sh
apt install cargo cmake gcc librust-rustix-dev librust-x11rb-dev make
```

`CARGO_HOME`, or `KARYO_CARGO_HOME` as a CMake option, names a directory outside
the source tree. Its `config.toml` selects the crates of the distribution, and
nothing is downloaded:

```toml
[source.crates-io]
replace-with = "debian"

[source.debian]
directory = "/usr/share/cargo/registry"
```

The source tree can be read-only and never gets a `Cargo.lock`. Every build takes
these steps in the directory `xclipboard-rust` of the build tree:

1. The previous program and its test installation are removed. If a later step
   fails, there is nothing to install or test.
2. `stage.cmake` updates `source`, a copy of the manifest and the Rust files.
3. `cargo generate-lockfile --offline` resolves the installed crates there.
4. `cargo build --offline --locked` compiles what has changed.

The same source is meant for rustix 0.38 in Debian 13 and rustix 1 in Ubuntu
26.04. They differ in the timeout type of `poll`, and `src/wait.rs` supports both
without a build option. A package needs the license notices of the crates that
Cargo links into the program.

## Test

The CTest `xclipboard-rust` runs `cargo test` on the copy and needs no X server.
`xclipboard-protocol` uses the program on a private Xvfb display and behind the
real bridge, as the [component](../../README.md) describes. To run Cargo by hand,
use the manifest in the copy, because Cargo writes the lock file next to it.
