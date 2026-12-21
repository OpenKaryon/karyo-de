# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in another empty container with the native transit test settings."""
from dataclasses import replace
import errno
from ipaddress import IPv4Address
import socket
import time

from native_vpn_chain import blocked, check, nft, sock, topology
from karyo_profiles.vpn_chain import ChainPolicy, OuterState, PathGeneration, Transport
from karyo_profiles.vpn_chain_guard import LEASE_SECONDS, TransitGate
from karyo_profiles.vpn_chain_service import ServiceGate, Uplink


def send(client, destination, allowed):
    try:
        client.sendto(b'service', destination.getsockname())
    except OSError as error:
        if allowed or error.errno not in (errno.EPERM, errno.EACCES):
            raise
    if allowed:
        payload, address = destination.recvfrom(1024)
        check(payload == b'service' and address == client.getsockname(), 'Wrong service payload or source')
    else:
        blocked(destination)


def main():
    topology()
    strict = ChainPolicy('org.example.Carrier', 'org.example.Inner', 'qa-exit')
    policy = replace(strict, outer_loss='direct-inner-only')
    path = PathGeneration(strict, Transport.THROUGH_OUTER, 'a' * 32)
    transit = TransitGate(path, socket.if_nametoindex('app'), IPv4Address('192.0.2.2'))
    carrier = Uplink(socket.if_nametoindex('tunnel'), IPv4Address('198.51.100.1'))
    direct = Uplink(socket.if_nametoindex('wan'), IPv4Address('203.0.113.1'))
    gate = ServiceGate(transit, carrier, direct)
    with (sock('tunnel', str(carrier.address)) as outer, sock('remote', '198.51.100.2') as relay,
          sock('wan', str(direct.address)) as physical, sock('remote', '203.0.113.2') as remote,
          sock('wan', str(carrier.address)) as stale):
        send(outer, relay, True)
        send(physical, remote, True)
        send(stale, remote, True)
        nft(gate.install())
        send(outer, relay, False)
        send(physical, remote, False)
        live = gate.update(OuterState.UP)
        nft(live)
        send(outer, relay, True)
        send(physical, remote, False)
        nft(gate.update(OuterState.LOST))
        send(outer, relay, False)
        send(physical, remote, False)
        path = PathGeneration(policy, Transport.DIRECT_INNER_ONLY, 'b' * 32)
        direct_gate, rotate = gate.replace_path(path)
        nft(rotate)
        nft(live, reject=True)
        for state in (OuterState.STARTING, OuterState.STOPPED):
            nft(direct_gate.update(state))
            send(physical, remote, False)
        grant = direct_gate.update(OuterState.LOST)
        nft(grant)
        send(physical, remote, True)
        send(stale, remote, False)
        send(outer, relay, False)
        nft(grant)
        time.sleep(LEASE_SECONDS + .25)
        send(physical, remote, False)
        nft(grant)
        send(physical, remote, True)
        recovered, rotate = direct_gate.replace_path(replace(path, transport=Transport.THROUGH_OUTER,
                                                            generation='c' * 32))
        nft(rotate)
        nft(grant, reject=True)
        send(physical, remote, False)
        send(outer, relay, False)
        nft(recovered.update(OuterState.UP))
        send(outer, relay, True)
        send(physical, remote, False)
        nft(recovered.close())
        send(outer, relay, False)
    print('PASS service startup, strict loss, explicit fallback, source check, expiry and recovery')


if __name__ == '__main__':
    main()
