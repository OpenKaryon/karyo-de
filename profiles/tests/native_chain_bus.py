# SPDX-License-Identifier: GPL-3.0-or-later
"""Three synthetic echo services in the diskless system bus fixture only."""
from pathlib import Path
import select
import subprocess as sp
import sys

from karyo_profiles.host_network_policy import NETWORK_DESTINATIONS

NAMES = tuple(name + '.KaryoTest' for name in NETWORK_DESTINATIONS)
INTERFACE = 'org.example.KaryoTest'


def fixture_policy():
    # Grant no real service name or API. A second UID proves that these
    # specific calls are available before the profile restriction is applied.
    return ('<busconfig><policy user="root">' +
            ''.join(f'<allow own="{name}"/>' for name in NAMES) +
            '</policy><policy context="default">' +
            ''.join(f'<allow send_destination="{name}" send_interface="{INTERFACE}" '
                    'send_member="Probe"/>' for name in NAMES) +
            '</policy></busconfig>')


def server():
    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib

    class Echo(dbus.service.Object):
        @dbus.service.method(INTERFACE, in_signature='', out_signature='s')
        def Probe(self):
            return 'ok'

    DBusGMainLoop(set_as_default=True)
    listeners = []
    for name in NAMES:
        bus = dbus.bus.BusConnection('unix:path=/run/dbus/system_bus_socket')
        if bus.request_name(name, flags=dbus.bus.NAME_FLAG_DO_NOT_QUEUE) != 1:
            raise RuntimeError('Test name occupied')
        listeners.append(Echo(bus, '/'))
    print('ready', flush=True)
    GLib.MainLoop().run()


def client(blocked):
    import dbus
    bus = dbus.bus.BusConnection('unix:path=/run/dbus/system_bus_socket')
    for name in NAMES:
        try:
            result = bus.call_blocking(name, '/', INTERFACE, 'Probe', '', (), timeout=3)
        except dbus.DBusException as error:
            if blocked and error.get_dbus_name() == 'org.freedesktop.DBus.Error.AccessDenied':
                continue
            raise
        if result != 'ok' or blocked:
            raise RuntimeError('Unexpected host bus reply')


def verify():
    script = ['/usr/bin/python3', '-B', str(Path(__file__).resolve())]
    with sp.Popen([*script, 'server'], stdout=sp.PIPE) as process:
        try:
            if not select.select([process.stdout], [], [], 10)[0] or process.stdout.readline() != b'ready\n':
                raise RuntimeError('No synthetic service listeners')
            for uid, mode in (('1002', 'allowed'), ('1003', 'blocked')):
                sp.run(['setpriv', '--reuid=' + uid, '--regid=' + uid, '--clear-groups',
                        *script, mode], timeout=15, check=True)
        finally:
            process.terminate()
            process.wait(timeout=6)
    print('PASS host network destinations excluded for the protected UID', flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['server']:
        server()
    elif sys.argv[1:] in (['blocked'], ['allowed']):
        client(sys.argv[1] == 'blocked')
    else:
        raise SystemExit(2)
