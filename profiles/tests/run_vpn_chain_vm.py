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


def login_inputs(archive, desktop):
    # Install actual entry scripts and the dedicated account/session PAM stack
    # only in the anonymous guest.
    for source, name in (
            (HERE.parent / 'session-entry.in', 'profile-session-entry'),
            (HERE.parent / 'session-wait.in', 'profile-session-wait'),
            (HERE.parents[1] / 'session/karyo-session.in', 'karyo-session'),
            (HERE.parent / 'pam.d/karyo-desktop', 'karyo-desktop')):
        body = source.read_text(encoding='utf-8')
        for field, path in (('LIBEXECDIR', '/usr/libexec'), ('BINDIR', '/usr/bin'), ('DATADIR', '/usr/share')):
            body = body.replace('@CMAKE_INSTALL_FULL_' + field + '@', path)
        data = body.encode('utf-8')
        spec = tarfile.TarInfo('lab/' + name)
        spec.size = len(data)
        archive.addfile(spec, io.BytesIO(data))
    if desktop:
        archive.add(HERE / 'native_vpn_chain_physical.py', arcname='lab/native_vpn_chain_physical.py')
        archive.add(HERE / 'native_vpn_chain_desktop.py', arcname='lab/native_vpn_chain_desktop.py')
    archive.add(HERE / 'native_vpn_chain_services.py', arcname='lab/native_vpn_chain_services.py')


def inputs(services=False, *, login=False, crash=False, desktop=False, worker=False):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode='w') as archive:
        data = (SYSTEM_INIT if services else INIT).encode('ascii')
        if services:
            data = data.replace(b'TimeoutStartSec=180', b'TimeoutStartSec=470' if worker else b'TimeoutStartSec=310')
        init = tarfile.TarInfo('init')
        init.size = len(data)
        archive.addfile(init, io.BytesIO(data))
        if services:
            script_text = GUEST.replace('python3 -B main.py', 'python3 -B main.py --crash') if crash else GUEST
            if desktop:
                script_text = GUEST.replace('python3 -B main.py', 'python3 -B main.py --desktop').replace(
                    'journalctl --no-pager -n 12', 'journalctl --no-pager -n 28\n    journalctl --no-pager -u qa-origin.service -n 12\n    tail -n 25 /home/qa*/.local/state/karyo/session.log')
            if worker:
                archive.add(HERE / 'native_worker_fixture.py', arcname='lab/tests/native_worker_fixture.py')
                archive.add(HERE / 'native_chain_worker.py', arcname='lab/native_chain_worker.py')
                archive.add(HERE / 'native_chain_bus.py', arcname='lab/native_chain_bus.py')
                archive.add(HERE.parent / 'org.karyo.desktops.policy.in', arcname='lab/policy.in')
                for helper in ('entrypoint.in', 'frontend.in'):
                    archive.add(HERE.parent / helper, arcname='lab/' + helper)
                runner = ('systemd-run --quiet --collect --wait --pipe --unit=karyo-profile-host.service '
                          '--working-directory=/lab /usr/bin/python3 -B native_chain_worker.py --desktop')
                script_text = GUEST.replace('python3 -B main.py', runner)
            data = script_text.encode('ascii')
            script = tarfile.TarInfo('lab/guest.sh')
            script.size = len(data)
            archive.addfile(script, io.BytesIO(data))
            if login:
                login_inputs(archive, desktop)
            test = 'native_vpn_chain_login.py' if login else 'native_vpn_chain_services.py'
            archive.add(HERE / test, arcname='lab/main.py')
        else:
            archive.add(HERE / 'native_vpn_chain_joined.py', arcname='lab/main.py')
        archive.add(HERE / 'native_vpn_chain_recovery.py', arcname='lab/native_vpn_chain_recovery.py')
        for path in (HERE.parent / 'karyo_profiles').glob('*.py'):
            archive.add(path, arcname='lab/karyo_profiles/' + path.name)
    return buf.getvalue()


def build(dist, tag, services, login, desktop):
    args = ['docker', 'build', '--build-arg', 'DIST=' + dist]
    if services:
        args.extend(['--build-arg', 'SERVICES=yes'])
    if login:
        args.extend(['--build-arg', 'LOGIN=yes'])
    recipe = (HERE / 'vpn_chain.Dockerfile').read_bytes()
    if desktop:
        # Never pass the working directory (including local artifacts) to Docker.
        # Build the committed graphical components, overlay live profile code at boot.
        context = io.BytesIO(subprocess.check_output(
            ['git', 'archive', '--format=tar', 'HEAD'], cwd=HERE.parents[1]))
        with tarfile.open(fileobj=context, mode='a') as archive:
            spec = tarfile.TarInfo('qa.Dockerfile')
            spec.size = len(recipe)
            archive.addfile(spec, io.BytesIO(recipe))
        recipe = context.getvalue()
        args.extend(['--build-arg', 'PAYLOAD=desktop', '-f', 'qa.Dockerfile'])
    subprocess.run([*args, '-t', tag, '-'], input=recipe, check=True, timeout=1200)


def guest_command(tag, *, services, login, desktop, uplink):
    boot = BOOT.replace('timeout 240', 'timeout 385') if services else BOOT
    if login:
        # Keep room for both the cpio archive and the unpacked graphics libraries.
        boot = boot.replace('-display none', '-device VGA -display none').replace('1536M', '2304M')
    if desktop:
        boot = boot.replace('2304M', '3072M')
    if uplink:
        # Only hub ports. Neither a host interface nor user-mode networking.
        ports = ' '.join(f'-netdev hubport,id=p{i},hubid=0 '
                         f'-device virtio-net-pci,netdev=p{i},mac=52:54:00:41:52:0{i}'
                         for i in (1, 2))
        boot = boot.replace('-nic none', ports).replace('rdinit=/init', 'karyo_test_hub=1 rdinit=/init')
    return [
        'docker', 'run', '--rm', '--pull=never', '--network=none', '--read-only',
        '--cap-drop=ALL', '--security-opt=no-new-privileges', '--pids-limit=64',
        '--memory=5g' if desktop else '--memory=4g' if login else '--memory=3g',
        '--tmpfs', '/tmp:rw,noexec,size=1600m,mode=1777', '-w', '/tmp',
        '-i', tag, 'sh', '-ec', boot,
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dist', choices=('trixie', 'resolute'))
    parser.add_argument('--build', action='store_true', help='Build the QA image from distribution packages')
    parser.add_argument('--services', action='store_true', help='Boot a service manager and private DNS units')
    parser.add_argument('--login', action='store_true', help='Exercise the inactive child login through PAM')
    parser.add_argument('--crash', action='store_true', help='Lose the login controller before seat activation')
    parser.add_argument('--desktop', action='store_true', help='Activate the compositor and launch from Start')
    parser.add_argument('--uplink', action='store_true', help='Connect two guest NICs to a private QEMU hub')
    parser.add_argument('--worker', action='store_true', help='Exercise outer activation with native polkit')
    args = parser.parse_args()
    if args.worker:
        args.desktop = args.uplink = True
    if args.uplink and not args.desktop:
        parser.error('The private hub requires --desktop')
    if args.desktop:
        if args.crash or args.login:
            parser.error('Choose one login scenario')
        args.login = True
    if args.crash and not args.login:
        parser.error('--crash requires --login')
    if args.login and args.services:
        parser.error('Choose one guest scenario')
    services = args.services or args.login
    tag = ('karyo-qa-desktop:' if args.desktop else 'karyo-qa-login:' if args.login else 'karyo-qa-services:' if services else 'karyo-qa-vm:') + args.dist
    if args.build:
        build(args.dist, tag, services, args.login, args.desktop)
    command = guest_command(tag, services=services, login=args.login, desktop=args.desktop, uplink=args.uplink)
    payload = inputs(services, login=args.login, crash=args.crash, desktop=args.desktop, worker=args.worker)
    if args.worker:
        command[-1] = command[-1].replace('timeout 385', 'timeout 535')
    result = subprocess.run(command, input=payload, stdout=subprocess.PIPE, timeout=565 if args.worker else 410 if services else 265)
    lines = result.stdout.decode('utf-8', 'replace').replace('\r', '').splitlines()
    print('\n'.join(lines))
    if args.worker and ('PASS outer activation with self authorization, TUN and retirement' not in lines
                        or 'PASS native password prompt answered in disposable guest' not in lines
                        or any('Exception ignored in:' in line for line in lines)):
        raise SystemExit('Missing native outer worker evidence')
    if args.login:
        required = ('PASS timed-out PAM login and its manager retired after owner loss' if args.crash
                    else 'PASS natural manager exit and cleanup after inactive PAM login')
        if args.desktop:
            required = 'PASS returned to the same guarded session with its original resolver and bus'
            if ('PASS cold switch and compositor identity' not in lines
                    or lines.count('PASS active shell and menu application used the guarded network') != 2
                    or 'PASS withdrawn resolver prevented a seat switch' not in lines):
                raise SystemExit('Missing live cross-workspace application and resolver observations')
            if 'PASS original desktop regained the seat and exchanged data' not in lines:
                raise SystemExit('Missing live neighbor observation')
        if 'PASS stored group mismatch refused before gateway creation' not in lines:
            raise SystemExit('Missing stored policy verification')
        if required not in lines:
            raise SystemExit('Missing requested PAM lifetime observation')
    if args.services and ('PASS independent transport resolver updates, private buses and application view' not in lines
                          or 'PASS direct outer caller and sealed reply isolated from the application bus' not in lines
                          or 'PASS only the main client process could activate from its shared service view' not in lines
                          or 'PASS both transport resolvers and buses survived quarantine and retired' not in lines
                          or 'PASS both transport views retired after application logout' not in lines):
        raise SystemExit('Missing transport resolver observation')
    if args.uplink and ('PASS transport resolvers captured by the first desktop entry' not in lines
                        or 'PASS closed startup and restricted recovery across isolated NICs' not in lines
                        or 'PASS existing carrier socket could not follow a different next hop' not in lines
                        or 'PASS inspection distinguished the application network from the physical peer' not in lines
                        or 'PASS original host routes and firewall inventory' not in lines):
        raise SystemExit('Missing guest physical forwarding observation')
    if not services and 'PASS pending exit edit survived owner death and journal recovery' not in lines:
        raise SystemExit('Missing persistent exit edit observation')
    if not services and 'PASS closed TCP recovery socket released its gateway port' not in lines:
        raise SystemExit('Missing orphaned TCP transport cleanup observation')
    if result.returncode or lines.count('QA_PASS') != 1 or 'QA_FAIL' in lines or 'VERSION_CODENAME=' + args.dist not in lines:
        raise SystemExit('Guest acceptance failed')


if __name__ == '__main__':
    main()
