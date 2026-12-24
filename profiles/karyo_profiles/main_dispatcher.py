# SPDX-License-Identifier: GPL-3.0-or-later
"""Internal PAM handoff on the root host socket; not a VPN provider API."""
import array
from dataclasses import asdict
import json
import logging
import os
from pathlib import Path
import socket
import stat
import struct

from .dns import discover_dns, supported_resolver_layout
from .cold_network import ColdNetwork, initial_seed
from .journal import JournalRetained
from .journal_dns import JournalDNS
from .journal_forwarding import JournalForwarding
from .journal_main import MainEntry
from .journal_network import JournalNetwork
from .journal_network_service import JournalNetworkService
from .host_network_policy import HostNetworkPolicy,policy_loader_ready
from .main_peer import MainPeer, object_identity
from .model import account_name, root_file
from .networks import NetworkCommand
from .runtime_policy import enabled, forwarding_ready
from .services import program_identity
from .storage import trusted_directory
from .underlay import discover_underlay

POLICY = Path("/etc/karyo/main_login.conf")
# The distribution's password stack includes lightdm and keeps its own
# PAM service name throughout prepare, logind registration and attach.
SERVICES = ("lightdm", "lightdm-autologin", "karyo-lightdm")
MAGIC = 0x4b4e4554


def managed_users(path=POLICY, *, store=None):
    directory = None
    try:
        directory = trusted_directory(path.parent)
        text = root_file(path.name, dir_fd=directory)
        info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            raise PermissionError("Main-login policy must be a private root-owned file")
        from .dispatcher import unique_object
        value = json.loads(text, object_pairs_hook=unique_object)
        if not isinstance(value, dict) or type(value.get("version")) is not int:
            raise ValueError("Invalid main-login policy")
        dynamic = value["version"] == 2
        keys = {"version", "users", "include_families"} if dynamic else {"version", "users"}
        if (set(value) != keys or value["version"] not in (1, 2)
                or (dynamic and value["include_families"] is not True)
                or not isinstance(value["users"], list) or not 1 <= len(value["users"]) <= 16):
            raise ValueError("Invalid main-login policy")
        users = tuple(account_name(name) for name in value["users"])
        if len(set(users)) != len(users):raise ValueError("Duplicate managed main account")
    except FileNotFoundError:
        return ()
    finally:
        if directory is not None:os.close(directory)
    if dynamic:
        # Called with the ownership lock held. Resolve the current set on
        # each prepare, including accounts created since the last boot.
        if store is None:raise ValueError("Missing workspace registry")
        owners = tuple(row[0] for row in store.ownership().families)
        users = tuple(dict.fromkeys(users + owners))
    return users


def prepare_entry(registry, account, peer, accounts, sessions):
    if not enabled():
        raise PermissionError("Main login requires explicitly enabled private desktop networking")
    forwarding_ready()
    supported_resolver_layout()
    program_identity('/usr/sbin/NetworkManager');policy_loader_ready()

    if registry.store.settings(account.name).vpn_chain is not None:
        raise PermissionError("The main login requires its configured VPN chain")
    command = NetworkCommand()
    seed = initial_seed(command, physical=discover_underlay, dns=discover_dns)
    network = dns = service = policy = provider = None
    try:
        network = JournalNetwork.prepare_main(registry.journal, registry.store, account,
                                             accounts=accounts, sessions=sessions, command=command)
        if seed.physical is None:
            ColdNetwork.start(registry.journal, network)
        else:
            JournalForwarding.start(registry.journal, network, seed.physical)
        dns = JournalDNS.start(registry.journal, network, seed, accounts=accounts,service_view='network-manager')
        service=JournalNetworkService.start(registry.journal,dns)
        policy=HostNetworkPolicy.start(registry.journal,dns)

        return MainEntry.prepare(registry.journal, dns, peer)
    except BaseException:
        if dns is not None:dns.release_handles()
        if network is not None and network.network.fd is not None:
            os.close(network.network.fd);network.network.fd = None
        raise
    finally:
        if provider is not None:provider.release_handles()
        if policy is not None:policy.release_handles()
        if service is not None:service.release_handles()


class MainDispatcher:
    def __init__(self, registry, accounts, sessions, *, users=None, prepare=prepare_entry,
                 program="/usr/sbin/lightdm", cgroup="/system.slice/lightdm.service", services=SERVICES):
        self.registry, self.accounts, self.sessions = registry, accounts, sessions
        self.users = users if users is not None else lambda: managed_users(store=registry.store)
        self.prepare = prepare
        self.interrupted = {}
        # Only trusted local construction can substitute the native QA harness.
        self.program, self.cgroup, self.services = program, cgroup, services

    def claim(self, connection):
        pid, uid, gid = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != 0 or gid != 0:return None
        for scope in self.registry.entries.values():
            # A retiring entry keeps its exited parent's pidfd. A caller with
            # the same PID is a new process and must be captured on its own.
            if (scope.peer is not None and scope.peer.fd is not None and scope.peer.origin["pid"] == pid
                    and not scope.peer.process.exited(scope.peer.fd)):
                scope.peer.matches(connection)
                return scope.peer, scope
        try:
            if object_identity("/proc/" + str(pid) + "/exe") != program_identity(self.program):return None
        except FileNotFoundError:return None
        # Capture root process lifetime before parsing even the PAM service.
        return MainPeer.capture(connection, self.services[0], program=self.program, cgroup=self.cgroup), None

    def _prepare(self, account, peer):
        # The controller serializes requests. Only remember a new record from
        # this attempt, before any graphical handoff was registered.
        journal = self.registry.journal
        previous = {row["token"] for row in journal.snapshot()["profiles"]}
        try:
            return self.prepare(self.registry, account, peer, self.accounts, self.sessions)
        except (OSError, RuntimeError, ValueError, TypeError):
            for row in journal.snapshot()["profiles"]:
                if (row["token"] not in previous and row.get("entry") == "main"
                        and row["account"] == asdict(account) and "main_login" not in row):
                    self.interrupted[account.name] = row["token"]
            raise

    def _recover_interrupted(self, name):
        from .journal_dns import recover_profiles
        from .journal_network import offline

        token = self.interrupted[name]
        journal, store = self.registry.journal, self.registry.store
        with store.locked():
            records = {r["token"]: r for r in journal.snapshot()["profiles"]}
            if token not in records:
                del self.interrupted[name]
                return
            record = records[token]
            account = self.accounts.account(name)
            if (name not in self.users() or store.ownership().is_child(name)
                    or token in self.registry.tokens or record.get("entry") != "main"
                    or record["account"] != asdict(account)
                    or {"session", "main_login", "workers", "provider"} & record.keys()):
                raise JournalRetained("Interrupted login changed ownership")
            offline(account, self.accounts, self.sessions)
        # Reuse the startup reconciler and its per-layer locks. Busy owners
        # and unacknowledged writes retain the receipt for a later review.
        recover_profiles(journal, store, accounts=self.accounts, sessions=self.sessions,
                         exclude=set(records) - {token})
        if any(row["token"] == token for row in journal.snapshot()["profiles"]):
            raise JournalRetained("Interrupted login resources are still present")
        del self.interrupted[name]

    def handle_if_claimed(self, connection):
        claimed = self.claim(connection)
        if claimed is None:return False
        peer, scope = claimed
        descriptors = ()
        status = 1
        try:
            from .dispatcher import receive
            packet = receive(connection, 4096, 2)
            if (not isinstance(packet, dict) or set(packet) != {"version", "operation", "user", "service"}
                    or type(packet["version"]) is not int or packet["version"] != 1
                    or packet["service"] not in self.services):
                raise ValueError("Invalid internal PAM request")
            name = account_name(packet["user"])
            operation = packet["operation"]
            if scope is None and operation == "login-prepare" and name in self.interrupted:
                self._recover_interrupted(name)
                peer.matches(connection)
            with self.registry.store.locked():
                if scope is None:
                    if operation != "login-prepare":raise JournalRetained("The main PAM entry was not prepared")
                    if name not in self.users():
                        status = 2  # Explicitly unmanaged; PAM returns IGNORE.
                    else:
                        if self.registry.store.ownership().is_child(name):
                            raise PermissionError("A child desktop cannot use a main PAM entry")
                        account = self.accounts.account(name)
                        peer.origin["service"] = packet["service"]
                        scope = self._prepare(account, peer)
                        self.registry.entries[scope.token] = scope
                        descriptors = scope.descriptors()
                        status = 0
                else:
                    if name != scope.manager.account.name or packet["service"] != peer.origin["service"]:
                        raise PermissionError("The main PAM request belongs to another entry")
                    peer.matches(connection)
                    if operation == "login-attach":scope.attach()
                    elif operation == "login-close":scope.close_hint()
                    else:raise ValueError("Unsupported main PAM transition")
                    status = 0
        except (OSError, RuntimeError, ValueError, TypeError):
            # Keep the PAM reply generic, but retain the original failure in
            # the controller journal rather than losing its preparation stage.
            # Logging a traceback does not include request packets or locals.
            logging.getLogger(__name__).exception("Main PAM handoff failed")
            status = 1
        finally:
            try:
                rights = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", descriptors))] if descriptors else []
                connection.settimeout(2)
                if connection.sendmsg([struct.pack("!III", MAGIC, status, len(descriptors))], rights) != 12:
                    raise OSError("Incomplete internal PAM reply")
            except OSError:pass  # Never retry a request after a broken reply.
            finally:
                for descriptor in descriptors:os.close(descriptor)
                if scope is None:peer.close()
        return True
