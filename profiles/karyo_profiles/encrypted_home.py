# SPDX-License-Identifier: GPL-3.0-or-later
"""fscrypt v2 homes: native login protectors and kernel-confirmed key retirement.

This module never implements cryptography or stores an unlock passphrase. The
caller holds the account store lock and owns account/session authorization.
"""
from dataclasses import asdict, dataclass
import errno
import fcntl
import json
import os
from pathlib import Path
import stat
import shutil
import struct
import subprocess

from .model import account_name, root_file
from .storage import atomic_write, trusted_directory

POLICY_EX = 0xc0096616
KEY_STATUS = 0xc080661a
ABSENT, PRESENT, INCOMPLETE = 1, 2, 3


class HomeEncryptionError(RuntimeError):
    pass


class HomeBusy(HomeEncryptionError):
    pass


def policy(fd):
    argument = bytearray(struct.pack("=Q", 24) + bytes(24))
    try:
        fcntl.ioctl(fd, POLICY_EX, argument, True)
    except OSError as error:
        if error.errno == errno.ENODATA:
            return None
        raise HomeEncryptionError("Home encryption policy could not be inspected") from None
    if struct.unpack_from("=Q", argument)[0] != 24 or argument[8] != 2:
        raise HomeEncryptionError("An encrypted workspace requires an fscrypt v2 policy")
    return bytes(argument[16:32]).hex()


def key_status(fd, identifier):
    if not isinstance(identifier, str) or len(identifier) != 32:
        raise HomeEncryptionError("Invalid captured home encryption policy")
    try:
        raw = bytes.fromhex(identifier)
    except ValueError:
        raise HomeEncryptionError("Invalid captured home encryption policy") from None
    argument = bytearray(128)
    struct.pack_into("=II", argument, 0, 2, 0)
    argument[8:24] = raw
    try:
        fcntl.ioctl(fd, KEY_STATUS, argument, True)
    except OSError:
        raise HomeEncryptionError("Home encryption key state is unavailable") from None
    value = struct.unpack_from("=I", argument, 64)[0]
    if value not in (ABSENT, PRESENT, INCOMPLETE):
        raise HomeEncryptionError("Unknown home encryption key state")
    return value


@dataclass(frozen=True)
class HomeIdentity:
    schema: int
    name: str
    uid: int
    gid: int
    path: str
    device: int
    inode: int
    policy: str


class EncryptedHomes:
    def __init__(self, directory=Path("/etc/karyo/encrypted-homes.d")):
        self.directory = Path(directory)

    @staticmethod
    def run(*arguments, password=None):
        # Never PATH lookup, never diagnostic/stdin in an exception or journal.
        binary = Path("/usr/bin/fscrypt")
        info = binary.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise HomeEncryptionError("Install the administrator-managed fscrypt package")
        try:
            result = subprocess.run([str(binary), *arguments],
                input=None if password is None else password + "\n", text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, close_fds=True,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"})
        except (OSError, subprocess.SubprocessError):
            raise HomeEncryptionError("The home encryption operation did not finish") from None
        if result.returncode:
            raise HomeEncryptionError("The home encryption operation did not complete")

    @staticmethod
    def preflight():
        try:
            info = Path("/usr/bin/fscrypt").lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise ValueError("The fscrypt program is unavailable")
            config = json.loads(root_file("/etc/fscrypt.conf"))
            if config.get("options", {}).get("policy_version") != "2" and config.get("options", {}).get("policy_version") != 2:
                raise ValueError("An fscrypt v2 configuration is required")
            session_stack = root_file("/etc/pam.d/common-session")
            if any("pam_fscrypt.so" in row.split() and "unlock_only" not in row.split()
                   for row in (line.partition("#")[0] for line in session_stack.splitlines())):
                raise ValueError("The desktop owner must control key retirement, not a generic PAM close hook")
            password_stack = root_file("/etc/pam.d/common-password")
            if not any("pam_fscrypt.so" in row.split() for row in
                       (line.partition("#")[0] for line in password_stack.splitlines())):
                raise ValueError("The maintained fscrypt password module must be enabled")
        except (OSError, ValueError):
            raise HomeEncryptionError("Initialize fscrypt v2 and enable its maintained PAM password module before creating encrypted workspaces") from None

    @staticmethod
    def open_home(account):
        home = Path(account.home)
        account_name(account.name)
        if home != Path("/home") / account.name:
            raise HomeEncryptionError("Encrypted workspace homes must use their local account directory")
        parent = trusted_directory(home.parent)
        try:
            parent_device = os.fstat(parent).st_dev
            fd = os.open(home.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                         dir_fd=parent)
        finally:
            os.close(parent)
        info = os.fstat(fd)
        if info.st_dev != parent_device:
            os.close(fd)
            raise HomeEncryptionError("Encrypted workspace homes must share their parent filesystem")
        if info.st_uid != account.uid or info.st_gid != account.gid or stat.S_IMODE(info.st_mode) != 0o700:
            os.close(fd)
            raise HomeEncryptionError("Encrypted workspace home ownership changed")
        return fd

    def capture(self, account):
        fd = self.open_home(account)
        try:
            info = os.fstat(fd)
            identifier = policy(fd)
            if identifier is None:
                raise HomeEncryptionError("The workspace home is not encrypted")
            return HomeIdentity(1, account.name, account.uid, account.gid, account.home,
                                info.st_dev, info.st_ino, identifier)
        finally:
            os.close(fd)

    def expected(self, account):
        directory = trusted_directory(self.directory)
        try:
            value = json.loads(root_file(account_name(account.name) + ".json", dir_fd=directory))
            actual = self.capture(account)
            if value != asdict(actual):
                raise HomeEncryptionError("Captured encrypted home identity changed")
            return actual
        finally:
            os.close(directory)

    def initialize(self, account, password, *, before_lock=None):
        if os.geteuid() != 0:
            raise PermissionError("Encrypted workspace creation requires the account helper")
        fd = self.open_home(account)
        try:
            if os.listdir(fd) or policy(fd) is not None:
                raise HomeEncryptionError("Encryption requires a newly created empty home")
        finally:
            os.close(fd)
        # Filesystem/config initialization is an explicit administrator operation;
        # do not change another filesystem's encryption features here.
        self.run("encrypt", account.home, "--source=pam_passphrase", "--user=" + account.name,
                 "--no-recovery", "--quiet", password=password)
        receipt = self.capture(account)
        directory = trusted_directory(self.directory, create=True)
        try:
            name = account.name + ".json"
            if name in os.listdir(directory):
                raise HomeEncryptionError("An existing encrypted home receipt cannot be replaced")
            atomic_write(directory, name, (json.dumps(asdict(receipt), sort_keys=True) + "\n").encode())
        finally:
            os.close(directory)
        try:
            # Match ordinary useradd skeletons, but only after encryption is active.
            skeleton = Path("/etc/skel")
            if skeleton.exists():
                source_fd = trusted_directory(skeleton)
                os.close(source_fd)
                for path in skeleton.rglob("*"):
                    info = path.lstat()
                    if (info.st_uid != 0 or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)
                            or stat.S_ISLNK(info.st_mode))
                            or not stat.S_ISLNK(info.st_mode) and info.st_mode & 0o6022):
                        raise HomeEncryptionError("The account skeleton is not administrator-owned")
                home = Path(account.home)
                for source in skeleton.iterdir():
                    target = home / source.name
                    if source.is_symlink():
                        os.symlink(os.readlink(source), target)
                    elif source.is_dir():
                        shutil.copytree(source, target, symlinks=True)
                    else:
                        shutil.copy2(source, target, follow_symlinks=False)
                for path in home.rglob("*"):
                    os.chown(path, account.uid, account.gid, follow_symlinks=False)
            if before_lock is not None:
                before_lock(account)
        finally:
            self.close(account)
        return receipt

    def close(self, account):
        expected = self.expected(account)
        # An open descriptor of the encrypted directory itself pins its key.
        # Inspect the key through the unencrypted parent on the same filesystem.
        fd = trusted_directory(Path(account.home).parent)
        try:
            if os.fstat(fd).st_dev != expected.device:
                raise HomeEncryptionError("The encrypted home filesystem boundary changed")
            identifier = expected.policy
            if key_status(fd, identifier) == ABSENT:
                return
            try:
                self.run("lock", account.home, "--all-users", "--quiet")
            except HomeEncryptionError:
                if key_status(fd, identifier) != ABSENT:
                    raise HomeBusy("Workspace files are still in use; encrypted storage remains open") from None
            self.expected(account)
            if key_status(fd, identifier) != ABSENT:
                raise HomeBusy("Encrypted storage closure has not been confirmed by the kernel")
        finally:
            os.close(fd)
