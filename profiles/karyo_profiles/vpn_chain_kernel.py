# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind a chain controller to network descriptors held by the root owner.

The lifetime owner supplies already captured (fd, identity) pairs, including
the application namespace. Keep all three open through retirement. Never
construct these references from user requests or persisted fd numbers.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import os
import subprocess

from .networks import NetworkError
from .vpn_chain_controller import ChainController


def _identity(info):
    return info.st_dev, info.st_ino


@dataclass(frozen=True)
class NetworkPin:
    fd: int
    identity: tuple

    def __post_init__(self):
        if (type(self.fd) is not int or self.fd < 3 or type(self.identity) is not tuple
                or len(self.identity) != 2 or any(type(n) is not int or n <= 0 for n in self.identity)):
            raise ValueError('Missing captured gateway identity')

    @contextmanager
    def checked(self):
        if os.getuid() != 0 or os.geteuid() != 0:
            raise PermissionError('Network transactions require the root owner')
        # Validate the duplicate used by the child. Concurrent close/reuse
        # of the original fd must never redirect a transaction.
        current = fcntl.fcntl(self.fd, fcntl.F_DUPFD_CLOEXEC, 3)
        try:
            if (self.identity != _identity(os.fstat(current))
                    or fcntl.ioctl(current, 0xb703) != 0x40000000):  # NS_GET_NSTYPE / CLONE_NEWNET
                raise NetworkError('Lost gateway network identity')
            for path in ('/proc/thread-self/ns/net', '/proc/1/ns/net'):
                if self.identity == _identity(os.stat(path)):
                    raise NetworkError('Refusing to configure the owner or host network')
            yield current
        finally:
            os.close(current)

    def _write(self, batch):
        # Only internal gate renderers may supply this input. The largest
        # combined update exceeds PIPE_BUF. communicate pumps a bounded pipe.
        if type(batch) is not bytes or not 0 < len(batch) <= 16384:
            raise ValueError('Invalid gateway transaction size')
        with self.checked() as current:
            subprocess.run(
                ['/usr/bin/nsenter', '--net=/proc/self/fd/' + str(current), '--',
                 '/usr/sbin/nft', '-f', '-'],
                pass_fds=(current,), input=batch, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C'}, cwd='/',
                timeout=2, check=True,
            )


def kernel_controller(service, carrier, recovery, *, applications, inner, outer):
    """Validate all roles before writing the first default-deny table."""
    roles = (applications, inner, outer)
    if any(type(pin) is not NetworkPin for pin in roles) or len({pin.identity for pin in roles}) != 3:
        raise ValueError('Expected three distinct captured networks')
    for pin in roles:
        with pin.checked():
            pass
    return ChainController(service, carrier, inner._write, outer._write, recovery=recovery)
