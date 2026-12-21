# SPDX-License-Identifier: GPL-3.0-or-later
"""Unprivileged command interface to the fixed polkit desktop helpers."""
import argparse
import os
from pathlib import PurePosixPath
import sys

from .model import account_name


def command(arguments, helper_directory):
    parser = argparse.ArgumentParser(prog="karyo-desktops", allow_abbrev=False)
    operations = parser.add_subparsers(dest="operation", required=True)
    listing = operations.add_parser("list", allow_abbrev=False, help="list your account family as JSON")
    listing.add_argument("--json", action="store_true", help="explicitly select the default JSON output")
    switching = operations.add_parser("switch", allow_abbrev=False, help="switch to a family desktop; start an isolated child when enabled")
    switching.add_argument("name", type=account_name)
    adding = operations.add_parser("add", allow_abbrev=False, help="create a child of your main account")
    adding.add_argument("name", nargs="?", type=account_name, default=None)
    adding.add_argument("--label", default="")
    adding.add_argument("--protection", choices=("none", "home", "separate"), default="none")
    adding.add_argument("--home-encryption", choices=("none", "fscrypt"), default="none")
    adding.add_argument("--on-leave", choices=("keep", "close"), default="keep")
    adding.add_argument("--password-stdin", action="store_true", help="read a separate password from stdin only")
    renaming = operations.add_parser('rename', allow_abbrev=False, help='rename a workspace without moving its home')
    renaming.add_argument('name', type=account_name)
    renaming.add_argument('--label', required=True)
    options = operations.add_parser('options', allow_abbrev=False, help='set workspace leave behavior')
    options.add_argument('name', type=account_name)
    options.add_argument('--on-leave', choices=('keep', 'close'), required=True)
    user = operations.add_parser('user-add', allow_abbrev=False, help='create an independent user with administrator authorization')
    user.add_argument('name', type=account_name)
    user.add_argument('--label', required=True)
    user.add_argument('--administrator', action='store_true')
    user.add_argument('--password-stdin', action='store_true', required=True)
    operations.add_parser('chain-start', allow_abbrev=False,
                          help='launch the registered outer client in this protected workspace')
    loss = operations.add_parser('chain-loss', allow_abbrev=False,
                                 help='choose the next login policy for loss of the outer transport')
    loss.add_argument('mode', choices=('block', 'direct-inner-only'))
    args = parser.parse_args(arguments)
    if args.operation == 'chain-loss':
        args.operation = 'chain-block' if args.mode == 'block' else 'chain-direct'
        parameters = []
    elif args.operation in {"list", "chain-start"}:
        parameters = []
    elif args.operation == "switch":
        parameters = [args.name]
    elif args.operation == 'options':
        parameters = [args.name, '--on-leave=' + args.on_leave]
    elif args.operation == 'rename':
        parameters = [args.name, '--label=' + args.label]
    elif args.operation == 'user-add':
        parameters = [args.name, '--label=' + args.label]
        if args.administrator:
            parameters.append('--administrator')
    else:
        if args.password_stdin != (args.protection == "separate"):
            parser.error("--password-stdin is required only for separate password protection")
        parameters = ([args.name] if args.name else []) + ["--label=" + args.label, "--protection=" + args.protection]
        if args.home_encryption != "none":
            parameters.append("--home-encryption=" + args.home_encryption)
        if args.on_leave != "keep":
            parameters.append("--on-leave=" + args.on_leave)
    # This directory is a literal configured at package build time, not a CLI,
    # environment, home directory or current-working-directory preference.
    directory = PurePosixPath(helper_directory)
    if not directory.is_absolute() or ".." in directory.parts:
        raise ValueError("Invalid installed desktop helper directory")
    return ["/usr/bin/pkexec", str(directory / ("desktop-" + args.operation)), *parameters]


def main(helper_directory):
    try:
        arguments = command(sys.argv[1:], helper_directory)
        # Replacing this ordinary-user process preserves native pkexec's caller
        # session, stdin-only password and exact helper result/exit status.
        os.execv(arguments[0], arguments)
    except (OSError, ValueError):
        print("karyo-desktops: Could not start the installed desktop operation.", file=sys.stderr)
        return 1
