# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the real PTY, working directory, argv forwarding and the Bash paste setup."""
from pathlib import Path
import os
import pty
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def read_until(terminal, token):
    output = b""
    deadline = time.monotonic() + 15
    while token not in output:
        ready, _, _ = select.select([terminal], [], [], max(0, deadline - time.monotonic()))
        assert ready, (token, output)
        output += os.read(terminal, 4096)
    return output


def check_bash_paste(bash, home):
    """Pasted text is neither highlighted by Readline nor run before Enter."""
    rcfile = Path(__file__).resolve().parents[1] / "data" / "bashrc"
    (home / ".bashrc").write_text("PS1='ready> '\n")
    environment = {"HOME": str(home), "PATH": os.environ["PATH"], "TERM": "xterm-256color",
                   "INPUTRC": os.devnull, "KARYO_PROMPT_DISABLE": "1", "LC_ALL": "C"}
    pid, terminal = pty.fork()
    if pid == 0:
        try:
            os.chdir(home)
            os.execve(bash, [bash, "--rcfile", str(rcfile), "-i"], environment)
        finally:
            os._exit(127)
    try:
        assert b"\x1b[?2004h" in read_until(terminal, b"ready> ")
        os.write(terminal, b"\x1b[200~: > first\n: > second\x1b[201~")
        assert b"\x1b[7m" not in read_until(terminal, b"second")
        os.write(terminal, b"\x03")
        read_until(terminal, b"ready> ")
        assert not (home / "first").exists() and not (home / "second").exists()
    finally:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        os.close(terminal)


def check(marker, options, arguments, expected_directory, **kwargs):
    script = 'out=$1; shift; printf "%s\\n" "$PWD" "$@" > "$out"'
    result = subprocess.run([sys.argv[1], *options, "-e", "/bin/sh", "-c", script,
                             "fixture", str(marker), *arguments],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, **kwargs)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    received = marker.read_text(encoding="utf-8").splitlines()
    assert received == [expected_directory, *arguments], received


with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    marker = root / "pty-result"
    script = 'printf "%s\\n" "$PWD" "$1" > "$2"'
    result = subprocess.run([sys.argv[1], "-w", directory, "-e", "/bin/sh", "-c",
                             script, "fixture", "argument with spaces", str(marker)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert marker.read_text().splitlines() == [directory, "argument with spaces"]

    # Options that Qt also recognizes, and a later -e or -w, belong to the command.
    check(root / "arguments", ["-w", directory],
          ["--session", "work", "-style", "fusion", "-e", "-w", "/", "Grüße $HOME"], directory)
    # An explicit root is kept; a launcher's inherited root still means home.
    check(root / "explicit-root", ["-w", "/"], [], "/")
    literal = root / "$HOME"
    literal.mkdir()
    check(root / "literal", ["-w", str(literal)], ["$HOME/bin", "$USER", "$HOME"], str(literal),
          env={**os.environ, "KARYO_TERMINAL_LITERAL_0": "existing"})
    check(root / "inherited-root", [], [], directory, cwd="/",
          env={**os.environ, "HOME": directory})

    bash = shutil.which("bash")
    variables = subprocess.run([bash, "--norc", "-c", "bind -v"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=15).stdout if bash else b""
    if b"enable-active-region" in variables:
        check_bash_paste(bash, root)
    else:
        print("skipped: the paste check needs Bash 5.2 or newer")
