#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Stock daemon startup/lifetime, deliberately without tailnet admission.

Run only in the two disposable service QA guests. This does not claim an
authenticated tunnel, exit node or graphical entry.
"""
import grp
import json
import os
from pathlib import Path
import pwd
import secrets
import socket
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.dns import discover_dns
from karyo_profiles.journal import RuntimeJournal
from karyo_profiles.journal_dns import JournalDNS
from karyo_profiles.journal_network import JournalNetwork, offline
from karyo_profiles.logind import Sessions
from karyo_profiles.networks import NetworkCommand
from karyo_profiles.storage import ConfigStore
from karyo_profiles.journal_network_service import JournalNetworkService
from karyo_profiles.stock_services import StockService
from native_network_service_recovery import restore_context
from karyo_profiles.underlay import discover_underlay
from native_main_network import Endpoints, client, host_snapshot, require, run


def identity(value):
    return (value['network'].network.identity, value['dns'].services.resolver.identity,
            value['tailscale'].unit.identity, value['tailscale'].state.identity)


def ordinary_operator(scope):
    account = scope.state.account
    name = 'karyo-operator-' + str(account.uid)
    options = ['/usr/bin/systemd-run', '--quiet', '--wait', '--pipe', '--collect',
        '--unit=karyo-tail-operator-' + scope.network.spec.token,
        '--property=User=' + str(account.uid), '--property=Group=' + str(account.gid)]
    options += ['--property=' + value for value in scope.files.plan.client_properties()]
    run(*options, '/usr/bin/tailscale', '--socket=' + str(scope.socket), 'set', '--hostname=' + name)
    preferences = json.loads(scope.cli('debug', 'prefs'))
    require(preferences.get('OperatorUser') == account.name and preferences.get('Hostname') == name,
            'The ordinary command did not update only its selected stock service')
    scope.verify()
    return {'ordinary_uid': account.uid, 'private_operator_mutation': True}


def main():
    require(os.getuid() == os.geteuid() == 0 and len(sys.argv) == 1, 'Root QA entry required')
    require(socket.gethostname() in ('karyo-remote-debian-qa', 'karyo-remote-ubuntu-qa'),
            'Use fresh independent service QA guests')
    root = Path(tempfile.mkdtemp(prefix='tailscale-lifecycle-', dir='/var/lib/karyo-qa'))
    print('Tailscale startup fixture: ' + str(root), flush=True)
    command, accounts, sessions = NetworkCommand(), LocalAccounts(), Sessions()
    baseline = host_snapshot(command)
    seed = discover_dns(discover_underlay(command), command)
    store = ConfigStore(root/'config', root/'no-legacy', root/'runtime')
    contexts, created = [], []
    evidence = {'version': command.run('/usr/bin/tailscale', 'version').splitlines()[0],
                'admission': 'not attempted', 'scope': 'Journaled stock service lifetime, ordinary LocalAPI; no tailnet admission'}
    with RuntimeJournal(root/'journal') as journal:
        try:
            for label in ('home', 'work'):
                occupied = {row.pw_uid for row in pwd.getpwall()} | {row.gr_gid for row in grp.getgrall()}
                uid = next(v for v in range(16200, 16300) if v not in occupied)
                name = 'karyo-tail-' + str(uid)
                home = Path('/home', name)
                require(not home.exists(), 'An existing fixture home must be retained')
                run('/usr/sbin/useradd', '-m', '-U', '-u', str(uid), '-s', '/bin/bash', name)
                account = accounts.by_uid(uid)
                created.append((account, (home.stat().st_dev, home.stat().st_ino)))
                run('/usr/sbin/chpasswd', input=name + ':' + secrets.token_urlsafe(32) + '\n')
                with store.locked():
                    network = JournalNetwork.prepare_main(journal, store, account,
                        accounts=accounts, sessions=sessions, command=command)
                    value = {'network': network, 'dns': None, 'endpoint': None, 'tailscale': None, 'service': None}
                    contexts.append(value)
                    before = journal.record(network.token)
                    journal.change(before, dict(before, network=dict(before['network'], contents='tunnel')))
                    network.network.contents = 'tunnel'
                    # Ubuntu's persistent link policy must observe an already
                    # assigned address, not replace a kernel-random one after
                    # the owner has recorded it.
                    command.run('/usr/bin/udevadm', 'settle', '--timeout=5')
                    network.network.verify()
                    host_link = network.network._inventory()[network.network.spec.interface]
                    peer_link = network.network._inventory(inside=True)['eth0']
                    require((host_link['address'], peer_link['address']) == network.network.spec.macs,
                            'A service replaced the explicitly assigned veth addresses')
                    require(Path('/sys/class/net', network.network.spec.interface,
                        'addr_assign_type').read_text().strip() == '3', 'The host MAC was not assigned explicitly')
                    dns = JournalDNS.start(journal, network, seed, accounts=accounts,
                                           service_view='network-manager')
                    value['dns'] = dns
                    endpoint = Endpoints(network.network.spec.host, label,
                        '198.18.0.' + str(len(contexts)))
                    value['endpoint'] = endpoint
                    service = JournalNetworkService.start(journal, dns, state_root=root/'state')
                    value['service'] = service
                    command.run('/usr/bin/busctl', '--address=' + dns.files.plan.bus_address,
                        '--timeout=3s', 'call', 'org.freedesktop.resolve1', '/org/freedesktop/resolve1',
                        'org.freedesktop.resolve1.Manager', 'SetLinkDNS', 'ia(iay)',
                        str(network.network.indices[1]), '1', '2', '4', *network.network.spec.host.split('.'))
                    evidence[label + '_before_daemon'] = client(dns, endpoint)
                    stock = service.ensure_stock()
                    scope = stock.scope
                    value['tailscale'] = scope
                    require(journal.snapshot()['schema'] == 22, 'The stock service was not journaled')
                    restored_network, restored_dns, restored_service = restore_context(journal, store, root, journal.record(network.token), accounts)
                    try:
                        restored_stock = restored_service.stock_service()
                        require(restored_stock.scope.unit.identity == scope.unit.identity, 'Fresh receipt restoration changed the worker')
                        require(restored_service.stock_pids() == set(scope.unit.consumer_pids()), 'The stock descendants are missing')
                        restored_service.ensure_stock()
                    finally:
                        restored_service.release_handles(); restored_dns.release_handles()
                        os.close(restored_network.network.fd); restored_network.network.fd = None
                    require(scope.status()['BackendState'] == 'NeedsLogin', 'Unexpected stock startup state')
                    evidence[label + '_operator'] = ordinary_operator(scope)
                    evidence[label + '_after_daemon'] = client(dns, endpoint)
            require(len({v['network'].network.identity for v in contexts}) == 2, 'Network stacks overlap')
            require(len({v['tailscale'].socket_identity for v in contexts}) == 2, 'Control sockets overlap')
            require(len({v['tailscale'].state.identity for v in contexts}) == 2, 'State directories overlap')
            first, neighbor = contexts
            captured = identity(neighbor)
            with store.locked():
                for value in contexts:
                    value['tailscale'].verify()
                    evidence[value['endpoint'].label + '_simultaneous'] = client(value['dns'], value['endpoint'])
                prior = first['tailscale'].unit.identity
                # A captured daemon crash must reopen its own durable instance,
                # without retiring or reconstructing the neighboring stack.
                run('/usr/bin/systemctl','kill','--kill-whom=main','--signal=KILL',first['tailscale'].unit.name)
                deadline=time.monotonic()+15
                while not first['tailscale'].unit.process.exited(first['tailscale'].unit.pidfd):
                    require(time.monotonic()<deadline,'The captured daemon did not exit after its signal')
                    time.sleep(.02)
                while True:
                    try:first['service'].refresh_stock();break
                    except RuntimeError:
                        if time.monotonic()>=deadline:raise
                        time.sleep(.1)
                first['tailscale']=first['service'].stock.scope
                require(first['tailscale'].unit.identity != prior,'Crash recovery reused the dead invocation')
                require(identity(neighbor)==captured,'Crash recovery changed the neighboring lifetime')
                neighbor['tailscale'].verify()
                evidence['work_during_home_daemon_crash']=client(neighbor['dns'],neighbor['endpoint'])
                evidence['home_crash_reopened_captured_stock_service']=True
                first['service'].stock.close();first['service'].stock = None
                require(identity(neighbor) == captured, 'Stopping Home changed the neighboring lifetime')
                neighbor['tailscale'].verify()
                evidence['work_while_home_stopped'] = client(neighbor['dns'], neighbor['endpoint'])
                first['tailscale'] = first['service'].ensure_stock().scope
                require(first['tailscale'].unit.identity != prior, 'The daemon reused its old invocation')
                require(first['tailscale'].status()['BackendState'] == 'NeedsLogin', 'Restart lost normal startup state')
                evidence['home_operator_after_restart'] = ordinary_operator(first['tailscale'])
                evidence['home_restarted'] = client(first['dns'], first['endpoint'])
                evidence['work_after_home_restart'] = client(neighbor['dns'], neighbor['endpoint'])
                require(identity(neighbor) == captured, 'Home restart changed a neighboring captured object')
                preferences = json.loads(neighbor['tailscale'].cli('debug', 'prefs'))
                neighbor_account = neighbor['tailscale'].state.account
                require(preferences.get('Hostname') == 'karyo-operator-' + str(neighbor_account.uid)
                    and preferences.get('OperatorUser') == neighbor_account.name,
                    'Home restart changed the neighboring stock daemon preferences')
                evidence['independent_stock_instances_and_restart'] = True
                evidence['captured_journal_restore_and_reuse'] = True
        finally:
            with store.locked():
                for value in reversed(contexts):
                    service = value['service']
                    if service is not None:
                        service.close()
                    elif value['tailscale'] is not None and not value['tailscale'].unit.closed:
                        value['tailscale'].close()
                for value in reversed(contexts):
                    if value['endpoint'] is not None: value['endpoint'].close()
                    if value['dns'] is not None: value['dns'].close()
                    value['network'].close()
            require(not journal.snapshot()['profiles'], 'Retain accounts while captured resources remain')
            for account, captured_home in reversed(created):
                offline(account, accounts, sessions)
                info = Path(account.home).stat()
                require(accounts.by_uid(account.uid) == account
                    and (info.st_dev, info.st_ino) == captured_home, 'The fixture account generation changed')
                run('/usr/sbin/userdel', '-r', account.name)
    require(host_snapshot(command) == baseline, 'Host network or resolver baseline changed')
    evidence['host_baseline_and_owned_cleanup'] = True
    (root/'result.json').write_text(json.dumps(evidence, indent=2) + '\n')
    print(json.dumps({'status': 'passed', 'evidence': str(root/'result.json'), **evidence}))


if __name__ == '__main__':
    main()
