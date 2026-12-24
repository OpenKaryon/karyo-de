# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the real PTY, working directory, argv forwarding and the Bash startup file."""
from contextlib import contextmanager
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

RCFILE = Path(__file__).resolve().parents[1] / "data" / "bashrc"


def read_until(terminal, token):
    output = b""
    deadline = time.monotonic() + 15
    while token not in output:
        ready, _, _ = select.select([terminal], [], [], max(0, deadline - time.monotonic()))
        assert ready, (token, output)
        output += os.read(terminal, 4096)
    return output


@contextmanager
def interactive_bash(bash, rcfile, home, **variables):
    """Bash on a PTY, started as the terminal does but with a clean environment."""
    environment = {"HOME": str(home), "PATH": os.environ["PATH"], "TERM": "xterm-256color",
                   "INPUTRC": os.devnull, "KARYO_PROMPT_DISABLE": "1", "LC_ALL": "C", **variables}
    pid, terminal = pty.fork()
    if pid == 0:
        try:
            os.chdir(home)
            os.execve(bash, [bash, "--rcfile", str(rcfile), "-i"], environment)
        finally:
            os._exit(127)
    try:
        yield terminal
    finally:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        os.close(terminal)


def check_bash_paste(bash, home):
    """Pasted text is neither highlighted by Readline nor run before Enter."""
    (home / ".bashrc").write_text("PS1='ready> '\n")
    with interactive_bash(bash, RCFILE, home) as terminal:
        assert b"\x1b[?2004h" in read_until(terminal, b"ready> ")
        os.write(terminal, b"\x1b[200~: > first\n: > second\x1b[201~")
        assert b"\x1b[7m" not in read_until(terminal, b"second")
        os.write(terminal, b"\x03")
        read_until(terminal, b"ready> ")
        assert not (home / "first").exists() and not (home / "second").exists()


def check_bash_completion(bash, root):
    """Tab completes without a ~/.bashrc; the package loads once and yields to the user."""
    # Stand-ins for the bash-completion package: its startup hook, and a script that counts its
    # loads and registers a completion right away, as the real one does for common commands.
    counted = "loads=$((loads + 1))\ncomplete -W checkout printf\n"
    package, hook, rcfile = root / "bash_completion", root / "hook", root / "rcfile"
    package.write_text("BASH_COMPLETION_VERSINFO=(2)\nshopt -s progcomp\n" + counted)
    hook.write_text("[ ! -r ~/.config/bash_completion ] || . ~/.config/bash_completion\n"
                    f"! shopt -q progcomp || . '{package}'\n")
    source, stock_hook = RCFILE.read_text(), "/etc/profile.d/bash_completion.sh"
    assert stock_hook in source
    rcfile.write_text(source.replace(stock_hook, str(hook)))

    mine, off = "complete -W checkout-mine printf\n", "shopt -u progcomp\n"
    cases = [
        (rcfile, {}, b"[1 checkout]"),
        # The account skeleton's ~/.bashrc loads the package by itself.
        (rcfile, {".bashrc": f". '{package}'\n"}, b"[1 checkout]"),
        (rcfile, {".bashrc": mine}, b"[0 checkout-mine]"),
        (rcfile, {".bashrc": off}, b"[0 checko]"),
        (rcfile, {".bashrc": "set -o posix\n"}, b"[0 checko]"),
        (rcfile, {".config/bash_completion": off}, b"[0 checko]"),
        (rcfile, {".config/bash_completion": off, ".bashrc": mine}, b"[0 checkout-mine]"),
    ]
    # The real package sources ~/.bash_completion whenever it loads.
    if Path("/usr/share/bash-completion/bash_completion").exists():
        cases.append((RCFILE, {".bash_completion": counted}, b"[1 checkout]"))
    else:
        print("skipped: the stock completion check needs the bash-completion package")
    for number, (startup, files, expected) in enumerate(cases):
        home = root / f"home-{number}"
        home.mkdir()
        for name, text in files.items():
            (home / name).parent.mkdir(exist_ok=True)
            (home / name).write_text(text)
        with interactive_bash(bash, startup, home, loads="0") as terminal:
            # Readline is ready for keys once it has turned bracketed paste on.
            read_until(terminal, b"\x1b[?2004h")
            # Print the number of loads and what Tab made of the last word.
            os.write(terminal, b"printf '[%s %s]\\n' \"$loads\" checko\t\r")
            output = read_until(terminal, b"]\r\n")
        assert expected in output, (files, expected, output)


def check_bash_prompt(bash, root):
    """The label is colored where color is wanted, stays literal and resets before the input."""
    home, tools = root.resolve() / "prompt-home", root / "prompt-tools"
    home.mkdir()
    tools.mkdir()
    (home / ".bashrc").write_text("PS1='ready> '\n")
    workspace = r"$(touch ran)`touch ran`\w%s"
    helper = tools / "karyo-workspace-context"
    helper.write_text(f"#!/bin/sh\nprintf '%s\\t%s\\n' sample '{workspace}'\n")
    helper.chmod(0o755)
    path = f"{tools}:{os.environ['PATH']}"
    label = f"sample[{workspace}]".encode()
    title = b"\x1b]0;" + label + b": " + os.fsencode(home) + b"\x07"
    color, reset = b"\x1b[1;32m", b"\x1b[0m"
    prompt = b"~# " if os.geteuid() == 0 else b"~$ "

    cases = [({}, True), ({"NO_COLOR": ""}, True), ({"NO_COLOR": "1"}, False),
             ({"TERM": "dumb"}, False), ({"TERM": "vt100"}, False)]
    for variables, colored in cases:
        expected = title + (color + label + reset if colored else label) + b":"
        with interactive_bash(bash, RCFILE, home, PATH=path, KARYO_PROMPT_DISABLE="0",
                              **variables) as terminal:
            output = read_until(terminal, prompt)
            assert expected in output, (variables, expected, output)
            assert colored or color not in output, (variables, output)
            # The hook leaves the status of the last command alone.
            os.write(terminal, b"false\r")
            assert expected in read_until(terminal, prompt)
            os.write(terminal, b"echo status=$?\r")
            read_until(terminal, b"status=1\r\n")
    assert not (home / "ran").exists()

    with interactive_bash(bash, RCFILE, home, PATH=path) as terminal:
        output = read_until(terminal, b"ready> ")
        assert label not in output and color not in output, output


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
        check_bash_completion(bash, root)
        check_bash_prompt(bash, root)
    else:
        print("skipped: the Bash checks need Bash 5.2 or newer")
