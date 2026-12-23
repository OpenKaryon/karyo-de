# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the real PTY, working directory and argv forwarding."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile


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
