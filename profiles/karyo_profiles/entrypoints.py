# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed privileged operations; no caller-selected owner, path or executable."""
import argparse
import json
import os
import select
import sys
import time

from .credentials import AccountOperationError, LocalAccounts, PasswordSync
from .logind import SessionError, Sessions, authorized_caller, listing
from .model import account_name
from .provision import AccountProvisioner, CreationError
from .management import WorkspaceNames, UserProvisioner
from .storage import ConfigStore
from .switching import DesktopStopped, ExistingSwitcher
from .runtime_policy import enabled as runtime_enabled
from .dispatcher import request as host_request


def read_password(fd=0, *, timeout=10):
    data = bytearray()
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError("The new desktop password input did not finish")
        block = os.read(fd, min(512, 1026 - len(data)))
        if not block:
            break
        data.extend(block)
        if len(data) > 1025:
            raise ValueError("The new password exceeds its limit")
    if not data.endswith(b"\n"):
        raise ValueError("A new password must be one complete input line")
    password = data[:-1].decode("utf-8")
    if not password or any(c in password for c in "\0\r\n"):
        raise ValueError("A new password must be one nonempty input line")
    return password


def add(arguments, *, environment, store, authorize=authorized_caller, provision=AccountProvisioner,
        password_input=read_password):
    parser = argparse.ArgumentParser(prog="karyo-desktop-add", allow_abbrev=False)
    parser.add_argument("name", nargs="?", default="")
    parser.add_argument("--label", default="")
    parser.add_argument("--protection", choices=("none", "home", "separate"), default="none")
    parser.add_argument("--home-encryption", choices=("none", "fscrypt"), default="none")
    parser.add_argument("--on-leave", choices=("keep", "close"), default="keep")
    args = parser.parse_args(arguments)
    caller = authorize(environment)
    password = password_input() if args.protection == "separate" else None
    account = provision(store).add(caller.uid, args.label or args.name, name=args.name,
                                   protection=args.protection, password=password,
                                   **({"home_encryption": args.home_encryption, "on_leave": args.on_leave}
                                      if args.home_encryption != "none" or args.on_leave != "keep" else {}))
    return {"user": account.name}


def list_desktops(arguments, *, environment, store, authorize=authorized_caller,
                  accounts=LocalAccounts, sessions=Sessions):
    if arguments:
        raise ValueError("Desktop listing accepts no owner, path or session arguments")
    caller = authorize(environment)
    with store.locked():
        return listing(caller, store, accounts(), sessions())


def switch_existing(arguments, *, environment, store, authorize=authorized_caller,
                    switcher=ExistingSwitcher, runtime=runtime_enabled, request=host_request):
    parser = argparse.ArgumentParser(prog="karyo-desktop-switch", allow_abbrev=False)
    parser.add_argument("name", type=account_name)
    args = parser.parse_args(arguments)
    caller = authorize(environment)
    if runtime():
        # Local pkexec authorization is still required. The host independently
        # derives this root process's native login account; no caller UID travels.
        return request({"version": 1, "operation": "switch", "name": args.name})
    return switcher(store).switch(caller, args.name)


def network_info(arguments, *, environment, authorize=authorized_caller,
                 runtime=runtime_enabled, request=host_request):
    if arguments:
        raise ValueError('Network inspection accepts no user, path or namespace arguments')
    authorize(environment)
    if not runtime():
        raise DesktopStopped('The optional desktop network owner is not enabled')
    return request({'version': 1, 'operation': 'network-info'})


def rename(arguments, *, environment, store, authorize=authorized_caller):
    parser = argparse.ArgumentParser(prog='karyo-workspace-rename', allow_abbrev=False)
    parser.add_argument('name', type=account_name)
    parser.add_argument('--label', required=True)
    args = parser.parse_args(arguments)
    caller = authorize(environment)
    return WorkspaceNames(store).rename(caller.uid, args.name, args.label)


def options(arguments, *, environment, store, authorize=authorized_caller):
    parser = argparse.ArgumentParser(prog='karyo-workspace-options', allow_abbrev=False)
    parser.add_argument('name', type=account_name)
    parser.add_argument('--on-leave', choices=('keep', 'close'), required=True)
    args = parser.parse_args(arguments)
    caller = authorize(environment)
    return WorkspaceNames(store).options(caller.uid, args.name, args.on_leave)


def add_user(arguments, *, environment, store, authorize=authorized_caller,
             provision=UserProvisioner, password_input=read_password):
    parser = argparse.ArgumentParser(prog='karyo-user-add', allow_abbrev=False)
    parser.add_argument('name', type=account_name)
    parser.add_argument('--label', required=True)
    parser.add_argument('--administrator', action='store_true')
    args = parser.parse_args(arguments)
    caller = authorize(environment)
    account = provision(store).add(caller.uid, args.label, name=args.name,
        password=password_input(), administrator=args.administrator)
    return {'user': account.name}


def execute(operation, arguments, *, environment=None, store=None):
    environment = os.environ if environment is None else environment
    store = ConfigStore() if store is None else store
    if operation == 'options':
        return options(arguments, environment=environment, store=store)
    if operation == 'rename':
        return rename(arguments, environment=environment, store=store)
    if operation == 'user-add':
        return add_user(arguments, environment=environment, store=store)
    if operation == "add":
        return add(arguments, environment=environment, store=store)
    if operation == "list":
        return list_desktops(arguments, environment=environment, store=store)
    if operation == "switch":
        return switch_existing(arguments, environment=environment, store=store)
    if operation in {'chain-block', 'chain-direct'}:
        if arguments:
            raise ValueError('The workspace policy helper accepts no arguments')
        from .chain_inventory import schedule
        mode = 'block' if operation == 'chain-block' else 'direct-inner-only'
        return schedule(store, authorized_caller(environment), mode, lambda: authorized_caller(environment))
    if operation == 'service-start':
        from .service_declaration import identifier
        parser = argparse.ArgumentParser(prog='karyo-workspace-service-start', allow_abbrev=False)
        parser.add_argument('id', type=identifier)
        args = parser.parse_args(arguments)
        authorized_caller(environment)
        if not runtime_enabled():raise DesktopStopped('The desktop network owner is not enabled')
        return host_request({'version': 1, 'operation': 'service-start', 'id': args.id})
    if operation in {'network-info', 'tailscale-start', 'chain-start'}:
        if operation == 'network-info':return network_info(arguments, environment=environment)
        if arguments:raise ValueError('The network service helper accepts no arguments')
        authorized_caller(environment)
        if not runtime_enabled():raise DesktopStopped('The desktop network owner is not enabled')
        return host_request({'version': 1, 'operation': operation})
    if operation in {"sync", "password-changed"}:
        if arguments:
            raise ValueError("This system operation accepts no arguments")
        synchronization = PasswordSync(store)
        if operation == "sync":
            synchronization.all(environment=environment)
        else:
            synchronization.after_password_change(environment=environment)
        return None
    raise ValueError("Unsupported privileged desktop operation")


def main(operation):
    try:
        result = execute(operation, sys.argv[1:])
        if result is not None:
            print(json.dumps(result))
        return 0
    except DesktopStopped as error:
        print("karyo-desktop: " + str(error), file=sys.stderr)
        return 3
    except CreationError as error:
        print("karyo-desktop: " + str(error), file=sys.stderr)
        return 2 if error.retained else 1
    except UnicodeError:
        print("karyo-desktop: Password input must use valid UTF-8.", file=sys.stderr)
        return 1
    except (PermissionError, ValueError, TimeoutError, AccountOperationError, SessionError) as error:
        print("karyo-desktop: " + str(error), file=sys.stderr)
        return 1
    except (OSError, RuntimeError):
        # Native diagnostics and tracebacks could include privileged account data.
        print("karyo-desktop: The desktop operation could not finish; administrator review is required.", file=sys.stderr)
        return 1
