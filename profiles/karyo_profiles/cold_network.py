# SPDX-License-Identifier: GPL-3.0-or-later
"""Start private desktops without an uplink, then attach the ordinary carrier.

An owned drop barrier covers the veth until forwarding and private DNS have
both reached their acknowledged normal state. It never substitutes a host
network view or an invented physical interface for an unavailable carrier.
"""
from dataclasses import asdict
import json
import sys

from .journal import JournalRetained
from .journal_forwarding_record import native_json
from .networks import NetworkError


def initial_seed(command, *, physical=None, dns=None):
    from .dns import DNSSeed, discover_dns
    from .underlay import discover_underlay
    read_physical = discover_underlay if physical is None else physical
    read_dns = discover_dns if dns is None else dns
    try:
        with command.bounded(8):
            return read_dns(read_physical(command), command)
    except (OSError, RuntimeError, ValueError) as error:
        # Network availability is not a prerequisite for a private graphical
        # login. Runtime/program/owner authorization is checked by the caller.
        reason = str(error).replace('\r', ' ').replace('\n', ' ')[:180]
        print('karyo-profile-host: private desktop starts without uplink (' + reason + ')',
              file=sys.stderr, flush=True)
        return DNSSeed(None, ())


def table_name(spec):
    return 'karyo_cold_' + spec.token


def validate_cold(value, spec):
    if not isinstance(value, dict) or set(value) != {'pending', 'proof', 'target'}:
        raise ValueError('Invalid cold-network receipt')
    if value['pending'] not in (None, 'create', 'remove'):
        raise ValueError('Invalid cold-network mutation')
    if value['target'] is not None:
        from .journal_dns_record import seed
        target = seed(value['target'])
        if target.physical is None:
            raise ValueError('Cold attachment needs a real discovered carrier')
    proof = value['proof']
    if proof is None:
        if value['pending'] != 'create' or value['target'] is not None:
            raise ValueError('Missing cold-network proof')
        return
    if value['pending'] == 'create' or not isinstance(proof, dict) or set(proof) != {'handle', 'rows'}:
        raise ValueError('Invalid acknowledged cold-network proof')
    if type(proof['handle']) is not int or not 0 < proof['handle'] < 2**64:
        raise ValueError('Invalid cold-network table identity')
    rows = proof['rows'];native_json(rows)
    if not isinstance(rows, list) or len(rows) != 4:
        raise ValueError('A cold barrier requires its table, chain and two rules')
    counts = {'table': 0, 'chain': 0, 'rule': 0}
    directions = []
    for entry in rows:
        if not isinstance(entry, dict) or len(entry) != 1:
            raise ValueError('Invalid cold-network object')
        kind, row = next(iter(entry.items()))
        if kind not in counts or not isinstance(row, dict) or row.get('family') != 'inet':
            raise ValueError('Invalid cold-network object family')
        counts[kind] += 1
        if kind == 'table':
            if (row.get('name') != table_name(spec) or row.get('handle') != proof['handle']
                    or row.get('comment') != spec.alias + ':cold'):
                raise ValueError('Cold-network ownership changed')
        else:
            if row.get('table') != table_name(spec) or type(row.get('handle')) is not int or row['handle'] <= 0:
                raise ValueError('Another cold-network object was recorded')
            if kind == 'chain':
                if any(row.get(key) != expected for key, expected in
                       {'name':'forward','type':'filter','hook':'forward','prio':-10,'policy':'accept'}.items()):
                    raise ValueError('The cold barrier forward hook changed')
            else:
                if row.get('chain') != 'forward':raise ValueError('Unknown cold-network rule chain')
                direction = next((key for key in ('iifname','oifname') if row.get('expr') == [
                    {'match':{'op':'==','left':{'meta':{'key':key}},'right':spec.interface}},
                    {'drop':None}]),None)
                if direction is None:raise ValueError('The cold barrier requires a veth drop rule')
                directions.append(direction)
    if counts != {'table': 1, 'chain': 1, 'rule': 2} or sorted(directions) != ['iifname','oifname']:
        raise ValueError('The cold barrier has an unexpected graph')


class ColdNetwork:
    def __init__(self, journal, owner):
        self.journal, self.owner = journal, owner
        self.network, self.token = owner.network, owner.token
        self.name = table_name(self.network.spec)

    def _nft(self, *arguments, input_data=None):
        return self.network.command.run('/usr/sbin/nft', *arguments, input_data=input_data)

    def snapshot(self):
        value = json.loads(self._nft('-j', 'list', 'table', 'inet', self.name))
        if not isinstance(value, dict) or not isinstance(value.get('nftables'), list):
            raise NetworkError('Invalid cold-network kernel response')
        rows = [row for row in value['nftables'] if 'metainfo' not in row]
        tables = [row['table'] for row in rows if isinstance(row, dict) and 'table' in row]
        if len(tables) != 1:
            raise NetworkError('The cold-network table lost its identity')
        proof = {'handle': tables[0].get('handle'), 'rows': rows}
        validate_cold({'pending': None, 'proof': proof, 'target': None}, self.network.spec)
        return proof

    def absent(self):
        value = json.loads(self._nft('-j', 'list', 'tables'))
        if not isinstance(value, dict) or not isinstance(value.get('nftables'), list):
            raise NetworkError('Invalid cold-network table inventory')
        return not any(row.get('table', {}).get('family') == 'inet'
                       and row['table'].get('name') == self.name for row in value['nftables'])

    @classmethod
    def start(cls, journal, owner):
        before = journal.record(owner.token)
        if (before['pending'] is not None or {'cold_network', 'forwarding', 'dns', 'session', 'main_login'} & before.keys()):
            raise JournalRetained('Cold startup requires its acknowledged empty network')
        scope = cls(journal, owner)
        scope.network._empty();scope.network.verify()
        if not scope.absent():
            raise JournalRetained('A cold-network table already occupies the requested identity')
        value = {'pending': 'create', 'proof': None, 'target': None}
        journal.change(before, dict(before, cold_network=value))
        interface = json.dumps(scope.network.spec.interface)
        script = (f'create table inet {scope.name} {{\n'
                  f' comment {json.dumps(scope.network.spec.alias + ":cold")};\n'
                  ' chain forward { type filter hook forward priority -10; policy accept;\n'
                  f'  iifname {interface} drop\n  oifname {interface} drop\n'
                  ' }\n}\n').encode('ascii')
        scope._nft('-f', '-', input_data=script)
        proof = scope.snapshot()
        before = journal.record(owner.token)
        journal.change(before, dict(before, cold_network=dict(value, pending=None, proof=proof)))
        return scope

    @classmethod
    def restore(cls, journal, owner):
        scope = cls(journal, owner)
        value = journal.record(owner.token)['cold_network']
        validate_cold(value, scope.network.spec)
        if value['proof'] is None:
            raise JournalRetained('An unacknowledged cold barrier requires review')
        scope.verify()
        return scope

    def verify(self):
        self.network.verify()
        value = self.journal.record(self.token)['cold_network']
        validate_cold(value, self.network.spec)
        if value['pending'] == 'create':
            raise JournalRetained('The cold barrier is not acknowledged')
        if value['pending'] == 'remove' and self.absent():
            return
        if self.snapshot() != value['proof']:
            raise JournalRetained('The cold-network barrier changed')

    def target(self, desired):
        from .dns_refresh import encoded
        self.verify()
        before = self.journal.record(self.token);value = before['cold_network']
        if value['pending'] is not None:
            raise JournalRetained('The cold-network barrier is retiring')
        target = encoded(desired)
        if target != value['target']:
            self.journal.change(before, dict(before, cold_network=dict(value, target=target)))

    def close(self, *, publish=False):
        self.verify()
        before = self.journal.record(self.token);value = before['cold_network']
        if publish:
            if (value['target'] is None or before.get('dns', {}).get('seed') != value['target']
                    or before.get('forwarding', {}).get('pending', 'absent') is not None):
                raise JournalRetained('Cold publication requires complete forwarding and private DNS')
        else:
            if {'dns', 'session', 'main_login', 'forwarding'} & before.keys():
                raise JournalRetained('Consumers and forwarding must close before the cold barrier')
            self.network._empty()
        self.journal.change(before, dict(before, cold_network=dict(value, pending='remove')))
        if not self.absent():
            self._nft('delete', 'table', 'inet', 'handle', str(value['proof']['handle']))
        if not self.absent():
            raise JournalRetained('Cold barrier removal was not acknowledged')
        before = self.journal.record(self.token);after = dict(before);after.pop('cold_network')
        self.journal.change(before, after)


def verify_cold(journal, owner):
    if 'cold_network' in journal.record(owner.token):
        ColdNetwork.restore(journal, owner).verify()


def attach_cold(scope, target):
    from .journal_forwarding import JournalForwarding
    from .route_refresh import refresh_routes
    from .network_uplink import refresh_desktop_uplink
    if getattr(scope, 'is_main', False) is True:scope.verify_context()
    barrier = ColdNetwork.restore(scope.journal, scope.network)
    before = scope.journal.record(scope.token)
    if before['cold_network']['pending'] == 'remove':
        refresh_desktop_uplink(scope)
        barrier.close(publish=True)
        scope.forwarding = JournalForwarding.restore(scope.journal, scope.network)
        return True
    scope.verify_consumers()
    barrier.target(target)
    try:
        if 'forwarding' not in scope.journal.record(scope.token):
            scope.forwarding = JournalForwarding.start(scope.journal, scope.network, target.physical, barrier=barrier)
        else:
            scope.forwarding = JournalForwarding.restore(scope.journal, scope.network)
        # Use the existing acknowledged warm transition even for the same
        # physical route: it owns the coordinated null-to-live DNS update.
        refresh_routes(scope.forwarding, scope.dns, target)
        scope.forwarding.verify();scope.dns.services.verify();scope.verify_consumers()
        refresh_desktop_uplink(scope)
        barrier.close(publish=True)
        return True
    except BaseException:
        if 'cold_network' in scope.journal.record(scope.token):scope.forwarding = None
        raise


def recover_cold(journal, store, *, accounts=None, sessions=None, command=None, exclude=()):
    from .credentials import LocalAccounts
    from .logind import Sessions
    from .journal_network import JournalNetwork, offline, restore_network
    accounts = LocalAccounts() if accounts is None else accounts
    sessions = Sessions() if sessions is None else sessions
    for record in journal.snapshot()['profiles']:
        if record['token'] in exclude or 'cold_network' not in record:continue
        if {'dns', 'session', 'main_login', 'forwarding'} & record.keys():
            raise JournalRetained('Cold retirement still has live profile owners')
        with store.locked():
            account = accounts.by_uid(record['account']['uid']);offline(account, accounts, sessions)
            if asdict(account) != record['account']:
                raise JournalRetained('The cold-network account changed')
            network = restore_network(store, record, command)
            if network is None:raise JournalRetained('The cold barrier requires its pinned namespace')
            try:ColdNetwork.restore(journal, JournalNetwork(journal, network)).close()
            finally:
                import os
                if network.fd is not None:os.close(network.fd);network.fd = None
