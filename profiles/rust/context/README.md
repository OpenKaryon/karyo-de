# karyo-workspace-context

This crate builds `karyo-workspace-context`, the command that tells an account
which workspace it is in. The terminal runs it before every prompt, so it is a
small native program. It only reads files and needs no privileges.

## Interface

| Arguments | Standard output | Status |
| --- | --- | --- |
| none | JSON object with `owner`, `workspace`, `label` and `home` | 0 |
| `--prompt` | owner and label, separated by a tab | 0 |
| any others | nothing | 2 |

If there is no valid presentation, or if it cannot be written, the status is 1 and
standard error says `Workspace presentation is unavailable`. The output is UTF-8 in
every locale.

The real user ID selects the account. The files are `/etc/passwd` and, each with
its own fallback to `/etc/openkaryon` if it is missing, `desktops.conf` and
`workspace-names.json` in `/etc/karyo`. Each is read once per run. A file that
exists but is invalid or not protected by root is an error and never falls back.
No option, variable or build setting selects another account or other files.

The profile tools in Python read the same files for everything else, so the crate
follows their rules, including those of Python for text and JSON. Labels
follow Unicode 15.1, the version of Python 3.13 in Debian 13. A Python with another
version can treat recently added characters differently.

## Build and install

`cmake/Profiles.cmake` builds the command for the complete desktop and for the
standalone `profiles` project. The main `README.md` lists the packages that this
needs and describes the Cargo home, by default that of the environment:

```sh
build=/path/to/build
cmake -S profiles -B "$build" -DKARYO_CARGO_HOME=/path/to/cargo-home
cmake --build "$build"
cmake --install "$build" --component profile-accounts-runtime
```

The source tree can be read-only and never gets a `Cargo.lock`. Every build
takes these steps in `$build/context-rust`:

1. The programs of the previous build are removed. If a later step fails, there
   is nothing to install.
2. `stage.cmake` updates `source`, a copy of the files that Cargo needs. It
   compares contents and removes files that the source tree no longer has.
3. `cargo generate-lockfile --offline` resolves the lock file in this copy from
   the installed crates.
4. `cargo build --offline --locked` compiles what has changed.

The target `clean` removes the whole directory. To run Cargo by hand, use the
manifest in the copy, because Cargo writes the lock file next to it.

The command is installed in `CMAKE_INSTALL_BINDIR`, component
`profile-accounts-runtime`. Callers find it by its name: the prompt in
`apps/terminal/data/bashrc`, the opening cover in
`shell/src/workspaceopening.cpp` and the session start in
`session/labwc/autostart`.

The component contains a program for one architecture. A package needs a matching
architecture field and the license notices of the crates that Cargo links into
the program.

## Test

```sh
ctest --test-dir "$build" -R profile-context --output-on-failure
sudo ctest --test-dir "$build" -R profile-context-reference --output-on-failure
```

The first command runs the tests of the crate and compares its results with a small
reference in the tests, which uses the metadata helpers of the profile tools. Root
repeats the comparison, because only root can prepare protected files and change the
real user ID.

The Python tests also run without Rust. They then check the shared cases in
`tests/presentation.jsonl` against the reference and the CMake integration with
a script in place of Cargo, and skip the rest:

```sh
python3 -B -m unittest discover -s profiles/tests -p 'test_rust_context*.py' -v
```

`KARYO_RUST_CONTEXT` and `KARYO_RUST_CONTEXT_FIXTURE` name the command and the
example `context_fixture` for them, which CTest does by itself. The example runs
the library on other files and is never installed.

### Installed command

A smoke test checks the results of the installed `--prompt`:

```sh
KARYO_RUST_CONTEXT_INSTALLED=/usr/bin/karyo-workspace-context \
python3 -B -m unittest discover -s profiles/tests -p test_rust_context_installed.py -v
```

The command runs for five made-up user IDs, in new mount, PID and network
namespaces. Their root directory is in memory and holds only made-up metadata, the
command and the `/usr` of the host, which is read-only. There is no network, and no
account, home directory or configuration of the host. Root can run the test. An
ordinary user needs the package `uidmap` and entries in `/etc/subuid` and
`/etc/subgid`.

## Source

| File | Responsibility |
| --- | --- |
| `main.rs` | arguments, output and exit status |
| `sources.rs`, `trusted.rs` | which files are read, and which are trusted |
| `presentation.rs` | the result for a user ID and the contents of the files |
| `accounts.rs`, `ownership.rs`, `names.rs` | one file format each |
| `policy.rs` | rules for account names and labels |
| `json.rs`, `text.rs`, `unicode.rs` | behavior of the Python standard library |
| `stage.cmake` | the copy that Cargo builds |
