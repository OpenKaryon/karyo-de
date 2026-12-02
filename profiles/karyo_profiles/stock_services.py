# SPDX-License-Identifier: GPL-3.0-or-later
"""Durable ownership of optional, unchanged workspace service daemons."""
import os

from .journal import JournalRetained
from .journal_dns import process_gone
from .journal_dns_record import identity, validate_unit
from .journal_service_state import state_receipt, restore_state
from .services import UnitIdentity
from .tailscale_service import TailscaleScope

PHASES = {'state-prepare', 'service-start', 'operator-prepare', 'service-stop'}


def validate_stock(value):
    if not isinstance(value, dict) or set(value) != {'tailscale'}:
        raise ValueError('Unsupported stock service collection')
    record = value['tailscale']
    if not isinstance(record, dict) or set(record) != {'pending', 'state', 'unit', 'socket'}:
        raise ValueError('Invalid stock service receipt')
    pending, state, unit, endpoint = (record[key] for key in ('pending', 'state', 'unit', 'socket'))
    if pending is not None and (not isinstance(pending, str) or pending not in PHASES):
        raise ValueError('Invalid stock service transition')
    if state is None:
        if pending != 'state-prepare' or unit is not None or endpoint is not None:
            raise ValueError('Missing stock service state')
        return
    if not isinstance(state, dict) or set(state) != {'directory', 'stamp', 'home'}:
        raise ValueError('Invalid stock service state')
    for node in state.values():identity(node)
    if pending == 'state-prepare':raise ValueError('Ambiguous stock state preparation')
    if unit is None:
        if pending != 'service-start' or endpoint is not None:raise ValueError('Missing stock worker')
    else:
        validate_unit(unit, 'bus');identity(endpoint)
        if pending == 'service-start':raise ValueError('Ambiguous stock worker launch')


def receipt(scope):
    from .journal_network_service import unit_receipt
    return unit_receipt(scope)


class StockService:
    def __init__(self, owner):
        self.owner = owner
        self.scope = TailscaleScope(owner.dns, state_root=owner.scope.state.path.parent.parent)

    def record(self):
        return self.owner.journal.record(self.owner.token)['network_service']['stock']['tailscale']

    def update(self, **changes):
        self.owner.update(stock={'tailscale': dict(self.record(), **changes)})

    @classmethod
    def start(cls, owner):
        owner.verify()
        value = owner.journal.record(owner.token)
        if 'stock' in value['network_service'] or 'provider' in value or value.get('workers'):
            raise JournalRetained('Another VPN worker already owns this workspace')
        result = cls(owner)
        result.scope.preflight()
        owner.update(stock={'tailscale': {'pending': 'state-prepare', 'state': None, 'unit': None, 'socket': None}})
        try:
            result.scope.prepare_state()
            result.update(pending='service-start', state=state_receipt(result.scope.state))
            result.launch()
            return result
        except BaseException:
            result.scope.release_handles()
            raise

    def launch(self):
        self.scope.start_prepared()
        self.update(pending='operator-prepare', unit=receipt(self.scope), socket=list(self.scope.socket_identity))
        self.scope.configure_operator()
        self.update(pending=None)
        self.verify()

    @classmethod
    def restore(cls, owner):
        result = cls(owner)
        try:
            value = result.record()
            validate_stock({'tailscale': value})
            if value['pending'] == 'state-prepare':
                raise JournalRetained('Unacknowledged stock state preparation requires review')
            scope, unit = result.scope, result.scope.unit
            restore_state(scope.state, value['state'])
            native = value['unit']
            if native is None:
                if unit.info()['LoadState'] != 'not-found' or os.path.lexists(scope.directory):
                    raise JournalRetained('An unacknowledged stock worker must be retained')
                unit.closed = True
                return result
            unit.identity = UnitIdentity(native['invocation'], native['pid'], '/system.slice/' + unit.name, native['start'])
            unit.executable, unit.attempted = tuple(native['exe']), True
            rows = unit.info()
            gone = process_gone(native['pid'], native['start'])
            if not gone:
                try:unit.pidfd = unit.process.open(native['pid'])
                except ProcessLookupError:gone = True
                else:gone = unit.process.exited(unit.pidfd)
            if gone:
                from .journal_network_service import NetworkServicePending
                if (rows['LoadState'] == 'loaded' and rows['Transient'] == 'yes'
                        and rows['InvocationID'] == native['invocation']
                        and rows['MainPID'] in {'0', str(native['pid'])}
                        and rows['ControlGroup'] in {'', unit.identity.cgroup}
                        and (rows['ActiveState'] not in {'inactive', 'failed'} or rows['ControlGroup']
                             or os.path.lexists(scope.directory))):
                    raise NetworkServicePending('The captured stock worker is still retiring')
                if rows['LoadState'] != 'not-found' and (
                        rows['Transient'] != 'yes' or rows['InvocationID'] != native['invocation']
                        or rows['MainPID'] != '0' or rows['ActiveState'] not in {'inactive', 'failed'} or rows['ControlGroup']):
                    raise JournalRetained('The stopped stock worker identity changed')
                if os.path.lexists(scope.directory) or unit.cgroup_pids():
                    raise JournalRetained('A stock worker retained consumers or runtime objects')
                unit.closed = True
                if unit.pidfd is not None:unit.process.close(unit.pidfd);unit.pidfd = None
            else:
                scope.socket_identity = tuple(value['socket'])
                if receipt(scope) != native:raise JournalRetained('The captured stock worker changed')
                unit.consumer_pids()
            return result
        except BaseException:
            result.scope.release_handles()
            raise

    def verify(self):
        value = self.record()
        if (value['pending'] is not None or self.scope.unit.closed
                or value['state'] != state_receipt(self.scope.state)
                or value['unit'] != receipt(self.scope)
                or value['socket'] != list(self.scope.socket_identity)):
            raise JournalRetained('The stock worker is not an acknowledged live service')
        self.scope.unit.consumer_pids()

    def resume(self):
        value = self.record()
        if value['pending'] == 'service-stop':
            raise JournalRetained('The stock worker is retiring')
        if self.scope.unit.closed:
            if self.scope.unit.info()['LoadState'] != 'not-found':
                raise JournalRetained('Wait for stock worker collection before retrying')
            self.scope.preflight()
            self.update(pending='service-start', unit=None, socket=None)
            self.scope.release_handles()
            self.scope = TailscaleScope(self.owner.dns, state_root=self.owner.scope.state.path.parent.parent)
            restore_state(self.scope.state, self.record()['state'])
            self.launch()
        elif value['pending'] == 'operator-prepare':
            self.scope.configure_operator();self.update(pending=None)
        self.verify()
        return self

    def close(self):
        value = self.record()
        if value['state'] != state_receipt(self.scope.state):raise JournalRetained('Stock state ownership changed')
        if not self.scope.unit.closed:
            if value['unit'] != receipt(self.scope):raise JournalRetained('Stock worker changed before stop')
            self.scope.unit.consumer_pids()
            self.update(pending='service-stop')
            self.scope.close()
        if self.scope.unit.info()['LoadState'] != 'not-found' or os.path.lexists(self.scope.directory):
            raise JournalRetained('Retain the workspace until the stock worker is collected')
        value = self.owner.journal.record(self.owner.token)['network_service'].copy()
        value.pop('stock')
        before = self.owner.journal.record(self.owner.token)
        self.owner.journal.change(before, dict(before, network_service=value))
        self.scope.release_handles()
