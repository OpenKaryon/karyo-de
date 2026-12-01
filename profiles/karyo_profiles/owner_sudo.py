# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit administrator activation; original sudo PAM services are untouched."""
from pathlib import Path
import os
import stat
import subprocess
import sys
import uuid
from .model import root_file
from .storage import ConfigStore, trusted_directory

POLICY=Path('/etc/sudoers.d/70-karyo-workspace-owner')
SERVICES={Path('/etc/pam.d/karyo-owner-sudo'): 'sudo', Path('/etc/pam.d/karyo-owner-sudo-i'): 'sudo-i'}
RULE='# Karyo workspace owner authentication; explicitly enabled by administrator.\nDefaults pam_service="karyo-owner-sudo", pam_login_service="karyo-owner-sudo-i"\n'


def contents(original):
    return ('# Karyo owner authentication; preserve the original account/session policy.\n'
        'auth requisite pam_karyo_owner.so original='+original+'\n'
        'account include '+original+'\nsession include '+original+'\n')


def existing(path):
    try:return root_file(path)
    except FileNotFoundError:return None


def publish(path, text, mode):
    directory=trusted_directory(path.parent,create=True);temporary='.karyo-owner-'+uuid.uuid4().hex
    fd=None
    try:
        fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=directory)
        data=text.encode();offset=0
        while offset<len(data):
            count=os.write(fd,data[offset:])
            if count<=0:raise OSError('Incomplete owner policy')
            offset+=count
        os.fchmod(fd,mode);os.fsync(fd);os.close(fd);fd=None
        os.replace(temporary,path.name,src_dir_fd=directory,dst_dir_fd=directory);os.fsync(directory)
    finally:
        if fd is not None:os.close(fd)
        try:os.unlink(temporary,dir_fd=directory)
        except FileNotFoundError:pass
        os.close(directory)


def apply(operation,module):
    if os.geteuid()!=0:raise PermissionError('Administrator required')
    expected={path:contents(original) for path,original in SERVICES.items()};expected[POLICY]=RULE
    with ConfigStore().locked():
        # Inspect all destinations before publishing or removing any policy.
        for path,text in expected.items():
            if existing(path) not in (None,text):raise ValueError('Existing owner policy needs administrator review')
        if operation=='enable':
            directory=trusted_directory(Path(module).parent)
            try:
                info=os.stat(Path(module).name,dir_fd=directory,follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_mode&0o022:raise ValueError('Untrusted PAM module')
            finally:os.close(directory)
            for original in SERVICES.values():
                if existing(Path('/etc/pam.d')/original) is None:raise ValueError('Original sudo PAM stack is missing')
            # Validate the native sudoers syntax before activating it.
            candidate=POLICY.with_name('.karyo-owner-candidate-'+uuid.uuid4().hex)
            publish(candidate,RULE,0o440)
            try:subprocess.run(['/usr/sbin/visudo','-c','-f',str(candidate)],capture_output=True,check=True,timeout=10)
            finally:candidate.unlink()
            for path,text in expected.items():
                if existing(path) is None:publish(path,text,0o440 if path==POLICY else 0o644)
        elif operation=='disable':
            for path in (POLICY,*SERVICES):
                if existing(path)==expected[path]:
                    directory=trusted_directory(path.parent)
                    try:os.unlink(path.name,dir_fd=directory);os.fsync(directory)
                    finally:os.close(directory)
        else:raise ValueError('Unsupported owner sudo operation')


def main(module):
    if sys.argv[1:] not in (['enable'],['disable']):return 2
    try:
        apply(sys.argv[1],module)
        print('Workspace owner sudo authentication '+('enabled' if sys.argv[1]=='enable' else 'disabled'))
        return 0
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
        print('Owner sudo setup did not finish; review the administrator policy files',file=sys.stderr)
        return 1
