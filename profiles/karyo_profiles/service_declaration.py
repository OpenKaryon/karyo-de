# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixed administrator declarations for unchanged namespace-local daemons."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from string import Formatter

from .journal import unique_object
from .model import root_file
from .services import program_identity
from .storage import trusted_directory
from .worker_declaration import IDENTIFIER

DIRECTORY = Path('/usr/share/karyo/workspace-services')
INNER_DIRECTORY = Path('/usr/share/karyo/inner-services')
FIELDS = {'state', 'runtime', 'socket', 'gid'}


def identifier(value):
    if not isinstance(value, str) or len(value) > 160 or IDENTIFIER.fullmatch(value) is None:
        raise ValueError('Invalid installed service declaration identifier')
    return value


@dataclass(frozen=True)
class ServiceDeclaration:
    identifier: str
    executable: str
    arguments: tuple
    socket: str
    workstation_only: bool
    digest: str
    state_directory: str = ""
    environment: tuple = ()
    empty_config: str = ""

    def render(self, *, state, runtime, socket, gid):
        return tuple(arg.format_map({'state': str(state), 'runtime': str(runtime), 'socket': str(socket), 'gid': str(gid)})
                     for arg in self.arguments)


def load(name, *, directory=DIRECTORY, expected=None):
    return _load(name, directory, expected, inner=False)


def load_inner(name, *, expected, directory=INNER_DIRECTORY):
    if not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{64}', expected):
        raise ValueError('Expected the installed service digest')
    return _load(name, directory, expected, inner=True)


def _environment(options):
    if not isinstance(options, dict) or len(options) > 12:
        raise ValueError('Expected fixed service environment settings')
    result = []
    for key, value in sorted(options.items()):
        if (not re.fullmatch(r'[A-Z][A-Z0-9]{1,23}_[A-Z][A-Z0-9_]{0,47}', key)
                or key.startswith(('DBUS_', 'LD_', 'SYSTEMD_', 'XDG_', 'LISTEN_', 'NOTIFY_'))):
            raise ValueError('Invalid service option name')
        if type(value) is bool:
            value = 'true' if value else 'false'
        elif value not in ('{state}', '{runtime}'):
            raise ValueError('Only boolean flags and owned directories may be exported')
        result.append(key + '=' + value)
    return tuple(result)


def _load(name, directory, expected, *, inner):
    name = identifier(name)
    fd = trusted_directory(directory)
    try:
        text = root_file(name + '.json', dir_fd=fd)
    finally:
        import os
        os.close(fd)
    value = json.loads(text, object_pairs_hook=unique_object)
    fields = {'schema', 'id', 'executable', 'arguments', 'socket', 'workstation_only'}
    if inner:
        fields.update(('environment', 'empty_config'))
    if (not isinstance(value, dict) or set(value) not in (fields, fields | {'state_directory'})
            or type(value['schema']) is not int or value['schema'] != (2 if inner else 1) or value['id'] != name
            or type(value['workstation_only']) is not bool):
        raise ValueError('Invalid installed service declaration')
    executable = value['executable']
    if (not isinstance(executable, str) or not executable.startswith('/') or '..' in Path(executable).parts
            or any(c in executable for c in '\0\r\n') or len(executable) > 512):
        raise ValueError('Invalid fixed service executable')
    program_identity(executable)
    arguments = value['arguments']
    if not isinstance(arguments, list) or not len(arguments) <= 32:
        raise ValueError('Invalid fixed service arguments')
    for arg in arguments:
        if not isinstance(arg, str) or not arg or len(arg) > 2048 or any(c in arg for c in '\0\r\n'):
            raise ValueError('Invalid fixed service argument')
        for _, field, spec, conversion in Formatter().parse(arg):
            if field is not None and (field not in FIELDS or spec or conversion):
                raise ValueError('Unsupported service context placeholder')
    socket = value['socket']
    if not isinstance(socket, str) or re.fullmatch(r'[a-z][a-z0-9_.-]{0,18}\.sock', socket) is None:
        raise ValueError('Invalid service socket basename')
    state_directory = value.get('state_directory', '')
    if (not isinstance(state_directory, str) or state_directory and
            re.fullmatch(r'/var/lib/[a-z][a-z0-9_-]{0,62}', state_directory) is None):
        raise ValueError('A private native state directory must select one fixed /var/lib child')
    if state_directory in ('/var/lib/karyo', '/var/lib/systemd', '/var/lib/dpkg', '/var/lib/apt'):
        raise ValueError('A service cannot shadow owner or package-manager state')
    options = _environment(value.get('environment', {}))
    config = value.get('empty_config', '')
    if not isinstance(config, str) or config and not re.fullmatch(r'[a-z][a-z0-9_-]{0,62}', config):
        raise ValueError('Expected a single configuration directory name')
    if inner and (len(arguments) > 16 or not any('{socket}' in item for item in arguments)):
        raise ValueError('A protected daemon needs the captured socket')
    digest = hashlib.sha256(text.encode()).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError('The active installed service declaration changed')
    return ServiceDeclaration(name, executable, tuple(arguments), socket, value['workstation_only'], digest, state_directory,
                              options, config)
