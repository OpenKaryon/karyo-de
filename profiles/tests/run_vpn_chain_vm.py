# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a diskless guest and run the nested tunnel fixture with no network."""
import argparse
import io
from pathlib import Path
import subprocess
import tarfile


HERE = Path(__file__).resolve().parent
INIT = """#!/bin/sh
export PYTHON_COLORS=0 NO_COLOR=1 PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs devtmpfs /dev
exec </dev/console >/dev/console 2>&1
mount -t tmpfs tmpfs /run
mount -t tmpfs tmpfs /tmp
# Match installed profile directory permissions inside this initramfs.
chmod 0755 / /run
chmod 1777 /tmp
echo QA_KERNEL
uname -sr
head -1 /etc/os-release
grep ^VERSION_CODENAME= /etc/os-release
ip -br link
cd /lab
if /usr/bin/python3 -B main.py; then echo QA_PASS; else echo QA_FAIL; fi
echo o > /proc/sysrq-trigger
busybox poweroff -f
sleep 5
"""
SYSTEM_INIT = """#!/bin/sh
set -eu
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C.UTF-8
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs devtmpfs /dev
exec </dev/console >/dev/console 2>&1
chmod 0755 /
[ -e /usr/sbin/sysctl ] || ln -s /usr/bin/busybox /usr/sbin/sysctl
mkdir -p /var/lib/dbus /var/log /var/tmp /root /home /etc/systemd/system
chmod 1777 /tmp /var/tmp
echo 'qauser:x:1003:1003::/home/qauser:/bin/sh' >> /etc/passwd
echo 'qauser:x:1003:' >> /etc/group
echo 'qauser:!:19000:0:99999:7:::' >> /etc/shadow
mkdir /home/qauser
chown 1003:1003 /home/qauser
ln -s ../run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
cat >/etc/systemd/system/qa-chain.service <<'EOF'
[Unit]
Requires=dbus.socket systemd-logind.service
After=dbus.socket systemd-logind.service
[Service]
Type=oneshot
StandardOutput=tty
StandardError=tty
TTYPath=/dev/console
WorkingDirectory=/lab
ExecStart=/bin/sh /lab/guest.sh
TimeoutStartSec=180
EOF
exec /usr/lib/systemd/systemd --unit=qa-chain.service
"""

GUEST = """#!/bin/sh
export PYTHON_COLORS=0 NO_COLOR=1 LC_ALL=C.UTF-8
echo QA_KERNEL
uname -sr
grep ^VERSION_CODENAME= /etc/os-release
ip -br link
if python3 -B main.py; then
    echo QA_PASS
else
    journalctl --no-pager -u user@1003.service -u systemd-logind.service -n 8
    journalctl --no-pager -n 12
    echo QA_FAIL
fi
echo o > /proc/sysrq-trigger
sleep 5
"""

BOOT = """set -eu
mkdir lab
tar --no-same-owner -xf -
chmod 755 init
find init lab -print0 | cpio --quiet --null -o -H newc > extra.cpio
cat /guest/base.cpio extra.cpio > image
du -h image
timeout 240 qemu-system-x86_64 -machine pc,accel=tcg -cpu max -smp 2 -m 1536M -nodefaults -display none -nic none -serial stdio -monitor none -no-reboot -kernel /guest/linux -initrd image -append 'console=ttyS0 quiet panic=-1 karyo_chain_test=disposable rdinit=/init loglevel=3 random.trust_cpu=on'"""


def inputs(services=False):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as archive:
        data = (SYSTEM_INIT if services else INIT).encode('ascii')
        init = tarfile.TarInfo('init')
        init.size = len(data)
        archive.addfile(init, io.BytesIO(data))
        if services:
            data = GUEST.encode('ascii')
            script = tarfile.TarInfo('lab/guest.sh')
            script.size = len(data)
            archive.addfile(script, io.BytesIO(data))
            archive.add(HERE / 'native_vpn_chain_services.py', arcname='lab/main.py')
        else:
            archive.add(HERE / 'native_vpn_chain_joined.py', arcname='lab/main.py')
        archive.add(HERE / 'native_vpn_chain_recovery.py', arcname='lab/native_vpn_chain_recovery.py')
        for path in (HERE.parent / 'karyo_profiles').glob('*.py'):
            archive.add(path, arcname='lab/karyo_profiles/' + path.name)
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dist', choices=('trixie', 'resolute'))
    parser.add_argument('--build', action='store_true', help='Build the QA image from distribution packages')
    parser.add_argument('--services', action='store_true', help='Boot a service manager and private DNS units')
    args = parser.parse_args()
    tag = ('karyo-qa-services:' if args.services else 'karyo-qa-vm:') + args.dist
    if args.build:
        extra = ['--build-arg', 'SERVICES=yes'] if args.services else []
        subprocess.run(['docker', 'build', '--build-arg', 'DIST=' + args.dist, *extra, '-t', tag, '-'],
                       input=(HERE / 'vpn_chain.Dockerfile').read_bytes(), check=True, timeout=900)
    command = [
        'docker', 'run', '--rm', '--pull=never', '--network=none', '--read-only',
        '--cap-drop=ALL', '--security-opt=no-new-privileges', '--pids-limit=64',
        '--memory=3g', '--tmpfs', '/tmp:rw,noexec,size=1100m,mode=1777', '-w', '/tmp',
        '-i', tag, 'sh', '-ec', BOOT,
    ]
    result = subprocess.run(command, input=inputs(args.services), stdout=subprocess.PIPE, timeout=265)
    lines = result.stdout.decode('utf-8', 'replace').replace('\r', '').splitlines()
    print('\n'.join(lines))
    if result.returncode or lines.count('QA_PASS') != 1 or 'QA_FAIL' in lines or 'VERSION_CODENAME=' + args.dist not in lines:
        raise SystemExit('Guest acceptance failed')


if __name__ == '__main__':
    main()
