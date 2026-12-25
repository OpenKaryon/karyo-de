# Rust family clipboard broker

The service behind `karyo-profile-clipboard --serve`. It shares the current text or
PNG selection between the accounts of one family, in memory only. The Wayland client
of the accounts is the Python module `karyo_profiles.clipboard_client`, and
`karyo_profiles.clipboard` contains its side of the protocol below.

## Build and install

`cmake/Profiles.cmake` builds the broker for the complete desktop and for the
standalone `profiles` project. The main `README.md` lists the packages that this
needs and describes `CARGO_HOME`:

```sh
cmake -S profiles -B build -DCMAKE_INSTALL_PREFIX=/usr \
    -DKARYO_CARGO_HOME="$CARGO_HOME"
cmake --build build
cmake --install build --component profile-clipboard-runtime
systemctl try-restart karyo-profile-clipboard.service
```

The installed `karyo-profile-clipboard` becomes
`libexec/karyo/profile-clipboard-broker` for `--serve`, and is the Python client for
everything else. A missing toolchain, crate or broker stops the configuration,
build, installation or service with an error. The installation enables nothing.

The source tree can be read-only. It contains no `Cargo.lock`, because a lockfile
for distribution crates is not portable. The build copies the manifest and the Rust
files to `clipboard-rust/source` in the build directory and resolves the crates
there once. A changed, added or removed file replaces the whole copy. After an
upgrade of the crates, `cmake --build build --clean-first` resolves them again.

The same sources build with rustix 0.38 from Debian 13 and rustix 1.1 from Ubuntu
26.04. `src/sockopt.rs` contains the only code that depends on the difference.

For packaging:

* the component contains a native program, so its package depends on the
  architecture and needs the license notices of the crates in the program;
* its Python client also needs the component `profile-accounts-runtime`.

## Contract

A frame is a big-endian `u32` size, from 34 bytes to 8 MiB + 128 bytes, and that
many bytes: version `1`, one operation, a 32-byte revision and a value. The value
is `text/plain;charset=utf-8` or `image/png`, a NUL and at most 8 MiB. The broker
does not decode it.

| Request | Meaning | Reply | Meaning |
| --- | --- | --- | --- |
| `G` | get | `D` | selection; the revision is SHA-256 of `D` and the value |
| `U` | replace | `C` | cleared; the revision is SHA-256 of `C` |
| `S` | publish if there is no state yet | `N` | the revision in the request is current |
| `C` | clear | `Z` | no state; zero revision |
| | | `E` | no shared family; zero revision |

Four connections are served at once, and a fifth is closed immediately. A request
has two seconds for each received block and six seconds in total. A reply has two
seconds for its header and two for its value. An interrupted request changes
nothing. The cache holds 16 families and 32 MiB in memory and drops the least
recently used family first.

* The service must not run as root. Descriptor 3 must be the one listening stream
  socket that systemd assigned to this process under the name `clipboard`, bound to
  the fixed path `/run/karyo/clipboard.sock`. The path must be a root-owned socket
  with mode 0666. A refused start prints its reason.
* Only `SO_PEERCRED` identifies a peer. An outsider gets `E` before its request is
  read and then has two seconds to finish it and to hang up, because an ordinary
  client sends first and reads later. At most four such connections are kept, and
  they do not count as requests.
* Membership is checked again after the request is complete, under the same lock as
  the change of the cache.
* `/etc/passwd` and `desktops.conf` are read for every check. They must be regular
  files that only root can change. A new `/etc/passwd` or different families drop
  all selections. Metadata that cannot be trusted does the same, and everybody is
  an outsider until it is repaired.
* A member whose name or user ID is not unique excludes its whole family.
* A listener that fails permanently ends the service with an error.

The ownership rules are native Rust instead of reused Python. Otherwise the
sandboxed broker would have to start Python for each request, or trust a user ID
that another process resolved. The shared `policy-corpus.json` and the comparison
tests guard against a difference from the Python profile tools, which read the same
files. There is one on purpose: a user ID in other than ASCII digits makes the whole
account database unusable here, while Python accepts such digits. `src/lib.rs` lists
the modules. The only `unsafe` block adopts descriptor 3 in `src/listener.rs`.

## Tests

```sh
ctest --test-dir build -R profile-clipboard --output-on-failure
```

`profile-clipboard-rust` runs `cargo test` on the copied sources.
`profile-clipboard-parity` compares the built broker with a small model in the tests
and with the Python profile tools. It also checks the CMake integration, with a
stand-in for Cargo. That part needs no Rust, and `CMAKE_GENERATOR` selects the
generator for it:

```sh
CMAKE_GENERATOR='Unix Makefiles' \
    python3 -B -m unittest discover -s profiles/tests -p test_rust_clipboard_entry.py -v
```

Some checks need root-owned files and real user IDs. Run them as root on a
disposable host, with a temporary directory that other users can enter.
`profile-clipboard-parity` then includes them. The Rust ones need an argument:

```sh
cargo test --offline --locked --manifest-path build/clipboard-rust/source/Cargo.toml \
    --target-dir build/clipboard-rust/target --test metadata -- --include-ignored
```

They create fixtures below `/root` and start the broker in a private mount
namespace with a synthetic `/etc` and `/run`. Without root they are reported as
ignored or skipped. No test touches a real clipboard, account or service.

Always give Cargo the copied manifest. With the one in the source tree it would
write `Cargo.lock` there.
