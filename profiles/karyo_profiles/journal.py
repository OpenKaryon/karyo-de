# SPDX-License-Identifier: GPL-3.0-or-later
"""Private write-ahead ownership journal for the host's first resource layer."""
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import uuid

from .credentials import LocalAccount
from .logind import session_id
from .model import account_name
from .networks import NetworkSpec
from .services import host_controller
from .storage import atomic_write, trusted_directory

LIMIT = 1024 * 1024
ADDRESS = Path("/run/karyo/profile-host")


class JournalRetained(RuntimeError):
    """Unproven or incomplete resources must remain untouched for review."""


def unique_object(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise ValueError("Duplicate host journal field")
        values[key] = value
    return values


def ordinary_uid(value, *, private=False):
    if type(value) is not int or not 1000 <= value < (17384 if private else 65534):
        raise ValueError("Invalid host journal desktop UID")


def validate_account(value):
    if not isinstance(value, dict) or set(value) != {"name", "uid", "gid", "home", "shell"}:
        raise ValueError("Invalid host journal account record")
    account_name(value["name"])
    ordinary_uid(value["uid"], private=True)
    if type(value["gid"]) is not int or not 0 <= value["gid"] < 2**32:
        raise ValueError("Invalid host journal account group")
    for name in ("home", "shell"):
        text = value[name]
        if (not isinstance(text, str) or len(text) > 4096 or not Path(text).is_absolute()
                or ".." in Path(text).parts or any(ord(c) < 32 or ord(c) == 127 for c in text)):
            raise ValueError("Invalid host journal account path")
    return LocalAccount(**value)


def validate_network(value):
    required = {"namespace", "indices", "macs"}
    if (not isinstance(value, dict) or not required <= set(value) or set(value) - required - {"contents"}
            or "contents" in value and value["contents"] != "tunnel"):
        raise ValueError("Invalid host journal network receipt")
    for name in ("namespace", "indices"):
        values = value[name]
        if (not isinstance(values, list) or len(values) != 2
                or any(type(item) is not int or not 0 < item < 2**64 for item in values)):
            raise ValueError("Invalid host journal kernel identity")
    macs = value["macs"]
    if (not isinstance(macs, list) or len(macs) != 2 or any(not isinstance(item, str)
            or re.fullmatch("[0-9a-f]{2}(?::[0-9a-f]{2}){5}", item) is None for item in macs)):
        raise ValueError("Invalid host journal link identity")


def validate_record(value):
    base={"token","account","source","pending","network"}
    if (not isinstance(value,dict) or not base<=set(value) or set(value)-base-{"dns","session","forwarding","provider","entry","main_login","network_service","host_bus","host_network_policy","workers","cold_network","vpn_chain","chain_dns","outer_dns","inner_dns","inner_service","activation_bus","outer_client","outer_workers"}
            or "session" in value and "dns" not in value):
        raise ValueError("Invalid host journal profile record")
    account = validate_account(value["account"])
    NetworkSpec(account.uid, value["token"])
    source = value["source"]
    if "entry" in value:
        if value["entry"] != "main" or source is not None:
            raise ValueError("A main preparation has no originating desktop login")
    else:
        if not isinstance(source, dict) or set(source) != {"id", "name", "uid", "vt"}:
            raise ValueError("Invalid host journal source login")
        session_id(source["id"]); account_name(source["name"]); ordinary_uid(source["uid"])
        if (source["name"] == account.name or source["uid"] == account.uid
                or type(source["vt"]) is not int or not 1 <= source["vt"] <= 63):
            raise ValueError("Invalid host journal source desktop")
    if value["pending"] is not None and (not isinstance(value["pending"], str) or value["pending"] not in {"create", "remove"}):
        raise ValueError("Invalid host journal mutation state")
    if value["network"] is None:
        if value["pending"] != "create":
            raise ValueError("Missing host journal resource receipt")
    else:
        if value["pending"] == "create":
            raise ValueError("Ambiguous host journal creation receipt")
        validate_network(value["network"])
    applications = None
    if 'vpn_chain' in value:
        if (value['pending'] is not None or value['network'] is None or 'contents' in value['network']
                or set(value) - base - {'vpn_chain', 'entry', 'forwarding', 'cold_network', 'dns', 'host_bus', 'host_network_policy', 'chain_dns', 'session', 'outer_dns', 'inner_dns', 'inner_service', 'activation_bus', 'outer_client', 'outer_workers'}):
            raise ValueError('Gateway domains require an exclusive, acknowledged upstream')
        from .journal_chain import validate_chain
        validate_chain(value['vpn_chain'], value['network'])
        if 'dns' in value:
            if value['vpn_chain']['pending'] is not None or not isinstance(value['dns'], dict):
                raise ValueError('Application DNS requires an acknowledged gateway')
            applications = value['vpn_chain']['proof']['domains']['apps']
    cold = value.get('cold_network')
    if 'cold_network' in value:
        if value['pending'] is not None or value['network'] is None:
            raise ValueError('Cold networking requires its acknowledged namespace')
        from .cold_network import validate_cold
        validate_cold(cold, NetworkSpec(account.uid,value['token']))
        if cold['pending']=='create' and {'dns','session','main_login'} & value.keys():
            raise ValueError('Cold barrier creation precedes its consumers')
    if "forwarding" in value:
        if value["pending"] is not None or value["network"] is None:
            raise ValueError("Forwarding requires its acknowledged network")
        from .journal_forwarding_record import validate_forwarding
        validate_forwarding(value["forwarding"],NetworkSpec(account.uid,value["token"]))
        if "dns" in value and value["forwarding"]["pending"] is not None:
            if not (cold is not None and cold['pending'] is None and cold['target'] is not None
                    and value['forwarding']['pending']=='create'):
                raise ValueError("DNS cannot coexist with an unguarded forwarding mutation")
    if "dns" in value:
        if value["pending"] is not None or value["network"] is None:
            raise ValueError("DNS requires an acknowledged live network receipt")
        from .journal_dns_record import validate_dns
        carrier=value.get('forwarding',{}).get('refresh')
        validate_dns(value["dns"], NetworkSpec(account.uid,value["token"]),account.gid,
                     routing=carrier is not None, applications=applications)
        if applications is None and value["dns"]["seed"]["physical"] is None and cold is None:
            raise ValueError("An upstream-free resolver requires its captured cold barrier")
        if applications is None and "forwarding" in value and value["dns"]["seed"]["physical"]!=value["forwarding"]["physical"]:
            guarded = cold is not None and cold['pending'] is None and cold['target'] is not None
            if not guarded and (carrier is None or value['dns']['seed'] not in (carrier['source_dns'],carrier['target'])):
                raise ValueError("Forwarding and DNS require the same physical seed or captured transition")
        if carrier is not None and carrier['step']==7:
            raise ValueError('Carrier cleanup requires closed DNS consumers')
    if {'outer_dns', 'inner_dns'} & value.keys():
        if applications is None:
            raise ValueError('Transport resolvers require their captured gateway and application resolver')
        from .journal_dns_record import validate_transports
        validate_transports(value, NetworkSpec(account.uid, value['token']), account.gid)
    if 'activation_bus' in value:
        from .chain_activation import validate_activation
        validate_activation(value)
    if 'outer_client' in value or 'outer_workers' in value:
        from .chain_worker import validate_outer
        validate_outer(value, account)
    if 'inner_service' in value:
        from .chain_inner import validate_inner
        validate_inner(value)
    if 'chain_dns' in value:
        if (applications is None or value['dns']['pending'] is not None
                or value['dns']['resolver'] is None):
            raise ValueError('The forwarder requires a captured application resolver')
        from .journal_forwarder import validate_forwarder
        validate_forwarder(value['chain_dns'], applications)
    if 'host_network_policy' in value:
        if ('dns' not in value or value['dns']['pending'] is not None or value['dns']['resolver'] is None
                or value['dns']['bus'] is None or 'host_bus' in value):
            raise ValueError('A host-network policy requires acknowledged DNS and the real host bus')
        from .host_network_policy import validate_host_network_policy
        validate_host_network_policy(value['host_network_policy'])
        if value['host_network_policy']['pending'] is not None and {'session', 'main_login'} & value.keys():
            raise ValueError('A login cannot coexist with a host-network policy mutation')
    if 'host_bus' in value:
        if ('dns' not in value or value['dns']['pending'] is not None or value['dns']['resolver'] is None
                or value['dns']['bus'] is None):raise ValueError('A host-service proxy requires acknowledged private DNS')
        from .journal_host_bus import validate_host_bus
        validate_host_bus(value['host_bus'])
        proof = value['host_bus']['unit']
        expected = applications if applications is not None else value['network']['namespace']
        if proof is not None and proof['namespace'] != expected:
            raise ValueError('The host-service proxy belongs to another namespace')
        if value['host_bus']['pending'] is not None:
            child = value.get('session')
            if child is not None and (child.get('bus_view') != 'host-proxy'
                                      or child['pending'] not in {'login-start','manager-close'}
                                      or child['graphical'] is not None):
                raise ValueError('The child login is not preparing or retiring its host-service proxy')
            main = value.get('main_login')
            if main is not None and (main.get('bus_view') != 'host-proxy'
                                     or main['pending'] not in {'entry-start','manager-close'}):
                raise ValueError('The main login is not preparing or retiring its host-service proxy')
    if 'network_service' in value:
        if ('dns' not in value or value['dns']['pending'] is not None
                or value['dns']['bus'] is None or value['dns']['resolver'] is None
                or value['dns'].get('view') != 'network-manager'
                or value['network'].get('contents') != 'tunnel'):
            raise ValueError('A private network service requires its acknowledged service DNS/network view')
        from .journal_network_service_record import validate_network_service, RESTART_PHASES
        service = value['network_service']
        validate_network_service(service)
        for stock in service.get('stock', {}).values():
            if stock['unit'] is not None and stock['unit']['namespace'] != value['network']['namespace']:
                raise ValueError('The stock worker belongs to another namespace')
        if service['unit'] is not None and service['unit']['namespace'] != value['network']['namespace']:
            raise ValueError('The private network worker belongs to another namespace')
        if ('session' in value or 'main_login' in value) and service['pending'] is not None and service['pending'] not in RESTART_PHASES:
            raise ValueError('A login cannot coexist with a private network service mutation')
    if 'workers' in value:
        if (value['network'] is None or value['network'].get('contents') != 'tunnel'
                or 'dns' not in value or value['dns']['pending'] is not None
                or value['dns']['bus'] is None or value['dns']['resolver'] is None):
            raise ValueError('Registered workers require their acknowledged private network and resolver')
        from .worker_record import validate_workers
        validate_workers(value['workers'],account.uid,account.gid,value['network']['namespace'])
    if "provider" in value:
        if ('network_service' in value and value['network_service']['pending'] is not None
                and value['network_service']['pending'] not in RESTART_PHASES):
            raise ValueError('A VPN provider requires its acknowledged base network service')
        if ("dns" not in value or value["dns"]["pending"] is not None
                or value["dns"]["bus"] is None or value["dns"]["resolver"] is None):
            raise ValueError("A provider requires acknowledged private DNS")
        from .optional_provider import validate_provider
        validate_provider(value["provider"])
        service = value["provider"]["service"]
        if service is not None and service["unit"]["namespace"] != value["network"]["namespace"]:
            raise ValueError("The provider journal namespace differs from its network")
        if (('session' in value or 'main_login' in value) and value['provider']['pending'] is not None
                and value['provider']['pending'] != 'restart-start'):
            raise ValueError("A session cannot coexist with a provider mutation")
    for login in (value.get('session',{}),value.get('main_login',{})):
        if isinstance(login,dict) and login.get('network_client') is True and value.get('network_service',{}).get('clients') is not True:
            raise ValueError('The login network-client environment requires its published worker context')
    if "session" in value:
        if value["dns"]["pending"] is not None or value["dns"]["bus"] is None or value["dns"]["resolver"] is None:
            raise ValueError("A session requires acknowledged private DNS services")
        from .journal_session_record import validate_session
        validate_session(value["session"],account)
        if "catalog" in value["session"] and "provider" not in value:
            raise ValueError("The private catalog requires its captured provider")
        child = value['session']
        if applications is not None and (
                'entry' in value or (child.get('bus_view') == 'host-proxy') == ('host_network_policy' in value)
                or 'chain_dns' not in value or value['chain_dns']['pending'] is not None):
            raise ValueError('Gateway login requires a child, filtered host bus and captured forwarder')
        if child.get('bus_view') == 'host-proxy' and child['graphical'] is not None:
            if 'host_bus' not in value or value['host_bus']['pending'] is not None:
                raise ValueError('A live child host-service view requires its acknowledged proxy')
    if "main_login" in value:
        if (value.get("entry") != "main" or "session" in value or "dns" not in value
                or value["dns"]["pending"] is not None or value["dns"]["bus"] is None
                or value["dns"]["resolver"] is None):
            raise ValueError("A main login requires its acknowledged private DNS and exclusive entry")
        from .journal_main_record import validate_main
        validate_main(value["main_login"], account)
        main = value['main_login']
        if main.get('bus_view') == 'host-proxy' and main['pending'] in {None,'login-close'}:
            if 'host_bus' not in value or value['host_bus']['pending'] is not None:
                raise ValueError('A live main host-service view requires its acknowledged proxy')


class RuntimeJournal:
    def __init__(self, path=ADDRESS, *, guard=host_controller):
        self.path, self.host_guard = Path(path), guard
        self.directory = self.lock = None
        self.directory_identity = self.lock_identity = self.file_identity = None
        self.data = self.raw = None
        self.known = set()
        self.pid = os.getpid()
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        if str(uuid.UUID(self.boot)) != self.boot:
            raise ValueError("Invalid host boot identity")
        try:
            self.host_guard()
            parent = trusted_directory(self.path.parent, create=True)
            try:
                try:
                    os.mkdir(self.path.name, 0o700, dir_fd=parent)
                    os.fsync(parent)
                except FileExistsError:
                    pass
                self.directory = os.open(self.path.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                                         | os.O_CLOEXEC, dir_fd=parent)
            finally:
                os.close(parent)
            info = os.fstat(self.directory)
            if info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700:
                raise PermissionError("Unsafe host journal directory")
            self.directory_identity = info.st_dev, info.st_ino
            self.lock = os.open("controller.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
                | os.O_NONBLOCK | os.O_CLOEXEC, 0o600, dir_fd=self.directory)
            info = os.fstat(self.lock)
            self.private_file(info)
            self.lock_identity = info.st_dev, info.st_ino
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise JournalRetained("Another host controller owns the journal") from None
            if set(os.listdir(self.directory)) - {"controller.lock", "state.json"}:
                raise JournalRetained("Unexpected host journal objects require review")
            self.raw, self.file_identity = self.read()
            self.data = ({"schema": 1, "boot": self.boot, "lock": list(self.lock_identity), "profiles": []} if self.raw is None
                         else json.loads(self.raw, object_pairs_hook=unique_object))
            self.validate(self.data)
            if self.raw is None:
                self.save(self.data)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def private_file(info):
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_nlink != 1 or info.st_size > LIMIT):
            raise PermissionError("Unsafe host journal file")

    def validate(self, data):
        if (not isinstance(data, dict) or set(data) != {"schema", "boot", "lock", "profiles"}
                or type(data["schema"]) is not int or not 1 <= data["schema"] <= 32 or data["boot"] != self.boot
                or data["lock"] != list(self.lock_identity)
                or not isinstance(data["profiles"], list) or len(data["profiles"]) > 64):
            raise JournalRetained("Unsupported or foreign-boot host journal requires review")
        names, uids, tokens = set(), set(), set()
        upstream, children = set(), set()
        for record in data["profiles"]:
            validate_record(record)
            if record['network'] is not None:
                identity = tuple(record['network']['namespace'])
                if identity in children:
                    raise ValueError('A profile uplink shares a gateway namespace')
                upstream.add(identity)
            chain = record.get('vpn_chain', {}).get('proof')
            if chain:
                for domain in chain['domains'].values():
                    if tuple(domain) in children or tuple(domain) in upstream:
                        raise ValueError('A gateway namespace belongs to another workspace')
                    children.add(tuple(domain))
            if 'vpn_chain' in record and 'host_network_policy' in record and data['schema'] < 32:
                raise ValueError('Protected login bus policy requires journal schema 32')
            if 'outer_client' in record and data['schema'] < 31:
                raise ValueError('Outer clients require journal schema 31')
            if 'activation_bus' in record and data['schema'] < 30:
                raise ValueError('Private worker activation requires journal schema 30')
            if 'inner_service' in record and data['schema'] < 29:
                raise ValueError('Inner services require journal schema 29')
            if 'outer_dns' in record and data['schema'] < 28:
                raise ValueError('Transport resolvers require journal schema 28')
            if 'vpn_chain' in record and 'session' in record and data['schema'] < 27:
                raise ValueError('A chained child session requires journal schema 27')
            if 'chain_dns' in record and data['schema'] < 26:
                raise ValueError('The private DNS forwarder requires journal schema 26')
            if 'vpn_chain' in record and 'dns' in record and data['schema'] < 25:
                raise ValueError('Gateway application DNS requires journal schema 25')
            if 'vpn_chain' in record and data['schema'] < 24:
                raise ValueError('Gateway domain receipts require journal schema 24')
            if 'registered' in record.get('network_service', {}).get('stock', {}) and data['schema'] < 23:
                raise ValueError('Declared workspace services require journal schema 23')
            if 'stock' in record.get('network_service', {}) and data['schema'] < 22:
                raise ValueError('Stock workspace services require journal schema 22')
            if any(login.get('stock_clients') for login in (record.get('session', {}), record.get('main_login', {}))) and data['schema'] < 22:
                raise ValueError('Stock client isolation requires journal schema 22')
            if 'workers' in record and data['schema'] < 21:
                raise ValueError('Registered workers require journal schema 21')
            if record.get('provider', {}).get('pending') == 'restart-start' and data['schema'] < 20:
                raise ValueError('Live provider-worker recovery requires journal schema 20')
            from .journal_network_service_record import RESTART_PHASES
            if record.get('network_service', {}).get('pending') in RESTART_PHASES and data['schema'] < 19:
                raise ValueError('Live network-worker recovery requires journal schema 19')
            if 'clients' in record.get('network_service',{}) and data['schema'] < 18:
                raise ValueError('Published network clients require journal schema 18')
            if 'host_network_policy' in record and data['schema'] < 17:
                raise ValueError('Host-network policy ownership requires journal schema 17')
            if 'host_bus' in record and data['schema'] < 14:
                raise ValueError('Host-service proxy ownership requires journal schema 14')
            if 'bus_view' in record.get('main_login',{}) and data['schema'] < 15:
                raise ValueError('Main host-service bus entry requires journal schema 15')
            if 'bus_view' in record.get('session',{}) and data['schema'] < 16:
                raise ValueError('Child host-service bus entry requires journal schema 16')
            if 'network_service' in record and data['schema'] < 13:
                raise ValueError('Private network workers require journal schema 13')
            if "view" in record.get("dns", {}) and data["schema"] < 12:
                raise ValueError("Network service views require journal schema 12")
            if "main_login" in record and data["schema"] < 11:
                raise ValueError("Main login ownership requires journal schema 11")
            if "entry" in record and data["schema"] < 10:
                raise ValueError("Main desktop preparation requires journal schema 10")
            if "dns" in record and data["schema"] < 2:
                raise ValueError("DNS ownership requires journal schema 2 or later")
            if "session" in record and data["schema"] < 3:
                raise ValueError("Session ownership requires journal schema 3 or later")
            if "forwarding" in record and data["schema"] < 4:
                raise ValueError("Forwarding ownership requires journal schema 4 or later")
            if "provider" in record and data["schema"] < 5:
                raise ValueError("Provider ownership requires journal schema 5 or later")
            if record["network"] is not None and "contents" in record["network"] and data["schema"] < 6:
                raise ValueError("Namespace tunnel delegation requires journal schema 6 or later")
            if "catalog" in record.get("session", {}) and data["schema"] < 7:
                raise ValueError("Scoped catalog ownership requires journal schema 7")
            if "refresh" in record.get("dns", {}) and data["schema"] < 8:
                raise ValueError("Live DNS refresh requires journal schema 8")
            if 'refresh' in record.get('forwarding',{}) and data['schema']<9:
                raise ValueError('Live carrier refresh requires journal schema 9')
            account = record["account"]
            if account["name"] in names or account["uid"] in uids or record["token"] in tokens:
                raise ValueError("Duplicate host journal profile identity")
            names.add(account["name"]); uids.add(account["uid"]); tokens.add(record["token"])

    def guard(self):
        self.host_guard()
        if self.pid != os.getpid() or self.directory is None or self.lock is None:
            raise PermissionError("The host journal controller identity changed")
        current = trusted_directory(self.path)
        try:
            info = os.fstat(current)
            if (set(os.listdir(current)) - {"controller.lock", "state.json"}
                    or (info.st_dev, info.st_ino) != self.directory_identity or stat.S_IMODE(info.st_mode) != 0o700):
                raise JournalRetained("The host journal directory identity changed")
        finally:
            os.close(current)
        info = os.stat("controller.lock", dir_fd=self.directory, follow_symlinks=False)
        self.private_file(info)
        if (info.st_dev, info.st_ino) != self.lock_identity:
            raise JournalRetained("The host journal lock identity changed")
        raw, identity = self.read()
        if raw != self.raw or identity != self.file_identity:
            raise JournalRetained("The host journal state was replaced or changed")

    def read(self):
        try:
            fd = os.open("state.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         dir_fd=self.directory)
        except FileNotFoundError:
            return None, None
        try:
            info = os.fstat(fd)
            self.private_file(info)
            data = bytearray()
            while True:
                block = os.read(fd, min(8192, LIMIT + 1 - len(data)))
                if not block:
                    break
                data.extend(block)
                if len(data) > LIMIT:
                    raise ValueError("Host journal exceeds its limit")
            return bytes(data), (info.st_dev, info.st_ino)
        finally:
            os.close(fd)

    def snapshot(self):
        self.guard()
        return json.loads(json.dumps(self.data))

    def save(self, data):
        self.guard()
        self.validate(data)
        raw = (json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode()
        if len(raw) > LIMIT:
            raise ValueError("Host journal exceeds its limit")
        atomic_write(self.directory, "state.json", raw, mode=0o600)
        observed, identity = self.read()
        if observed != raw:
            raise JournalRetained("Host journal publication was not captured")
        self.data, self.raw, self.file_identity = json.loads(raw), raw, identity

    def begin(self, account, source):
        return self._begin(account, {"id": source.id, "name": source.name,
                                    "uid": source.uid, "vt": source.vt})

    def begin_main(self, account):
        """Record offline preparation, not authentication or a live login."""
        return self._begin(account, None, main=True)

    def _begin(self, account, source, *, main=False):
        data = self.snapshot()
        if any(record["token"] not in self.known or record["pending"] is not None
                or record.get('vpn_chain', {}).get('pending') is not None
                or record.get('chain_dns', {}).get('pending') is not None
                or any(record.get(key, {}).get('pending') is not None for key in ('outer_dns', 'inner_dns', 'inner_service', 'activation_bus', 'outer_client'))
                or ("dns" in record and record["dns"]["pending"] is not None)
                or "refresh" in record.get("dns", {})
                or ("session" in record and record["session"]["pending"] is not None)
                or ("main_login" in record and record["main_login"]["pending"] is not None)
                or ('host_bus' in record and record['host_bus']['pending'] is not None)
                or ('host_network_policy' in record and record['host_network_policy']['pending'] is not None)
                or ('network_service' in record and record['network_service']['pending'] is not None)
                or ("forwarding" in record and record["forwarding"]["pending"] is not None)
                or 'refresh' in record.get('forwarding',{})
                or ("provider" in record and record["provider"]["pending"] is not None) for record in data["profiles"]):
            # Complete current leases may coexist; unresolved mutation intent
            # blocks new allocation even when this controller created it.
            raise JournalRetained("Existing profile resources require reconciliation")
        token = uuid.uuid4().hex
        record = {"token": token, "account": asdict(account), "source": source,
                  "pending": "create", "network": None}
        if main:
            record["entry"] = "main"
            data["schema"] = max(data["schema"], 10)
        data["profiles"].append(record)
        self.save(data)
        self.known.add(token)
        return token

    def record(self, token):
        matches = [value for value in self.snapshot()["profiles"] if value["token"] == token]
        if len(matches) != 1:
            raise JournalRetained("The captured profile journal entry disappeared")
        return matches[0]

    def change(self, expected, replacement):
        data = self.snapshot()
        matches = [value for value in data["profiles"] if value["token"] == expected["token"]]
        if matches != [expected]:
            raise JournalRetained("The captured profile journal entry changed")
        data["profiles"].remove(expected)
        if replacement is not None:
            data["profiles"].append(replacement)
        if replacement is not None and 'vpn_chain' in replacement and 'host_network_policy' in replacement:
            data['schema'] = max(data['schema'], 32)
        if replacement is not None and 'outer_client' in replacement:
            data['schema'] = max(data['schema'], 31)
        if replacement is not None and 'activation_bus' in replacement:
            data['schema'] = max(data['schema'], 30)
        if replacement is not None and 'inner_service' in replacement:
            data['schema'] = max(data['schema'], 29)
        if replacement is not None and 'outer_dns' in replacement:
            data['schema'] = max(data['schema'], 28)
        if replacement is not None and 'vpn_chain' in replacement and 'session' in replacement:
            data['schema'] = max(data['schema'], 27)
        if replacement is not None and 'chain_dns' in replacement:
            data['schema'] = max(data['schema'], 26)
        if replacement is not None and 'vpn_chain' in replacement:
            data['schema'] = max(data['schema'], 25 if 'dns' in replacement else 24)
        if replacement is not None and any(login.get('stock_clients') for login in (replacement.get('session', {}), replacement.get('main_login', {}))):data['schema'] = max(data['schema'],22)
        if replacement is not None and 'workers' in replacement:data['schema'] = max(data['schema'],21)
        if replacement is not None and "dns" in replacement:
            data["schema"] = max(data["schema"],2)
            if "view" in replacement["dns"]:data["schema"] = max(data["schema"],12)
        if replacement is not None and 'host_bus' in replacement:
            data['schema'] = max(data['schema'],14)
        if replacement is not None and 'host_network_policy' in replacement:
            data['schema'] = max(data['schema'],17)
        if replacement is not None and 'bus_view' in replacement.get('main_login',{}):
            data['schema'] = max(data['schema'],15)
        if replacement is not None and 'bus_view' in replacement.get('session',{}):
            data['schema'] = max(data['schema'],16)
        if replacement is not None and 'network_service' in replacement:
            data['schema'] = max(data['schema'],13)
            if 'stock' in replacement['network_service']:data['schema'] = max(data['schema'],22)
            if 'registered' in replacement['network_service'].get('stock', {}):data['schema'] = max(data['schema'],23)
            if 'clients' in replacement['network_service']:data['schema'] = max(data['schema'],18)
            from .journal_network_service_record import RESTART_PHASES
            if replacement['network_service']['pending'] in RESTART_PHASES:data['schema'] = max(data['schema'],19)
        if replacement is not None and "session" in replacement:
            data["schema"] = max(data["schema"],3)
        if replacement is not None and "main_login" in replacement:
            data["schema"] = max(data["schema"],11)
        if replacement is not None and "forwarding" in replacement:
            data["schema"] = max(data["schema"], 4)
        if replacement is not None and "provider" in replacement:
            data["schema"] = max(data["schema"], 5)
            if replacement['provider']['pending'] == 'restart-start':data['schema'] = max(data['schema'], 20)
        if replacement is not None and replacement["network"] is not None and "contents" in replacement["network"]:
            data["schema"] = max(data["schema"], 6)
        if replacement is not None and "catalog" in replacement.get("session", {}):
            data["schema"] = max(data["schema"], 7)
        if replacement is not None and "refresh" in replacement.get("dns", {}):
            data["schema"] = max(data['schema'],8)
        if replacement is not None and 'refresh' in replacement.get('forwarding',{}):
            data['schema']=max(data['schema'],9)
        self.save(data)
        if replacement is None:
            self.known.discard(expected["token"])

    def close(self):
        # Retain all on-disk receipts; closing descriptors is never recovery.
        if self.lock is not None:
            os.close(self.lock); self.lock = None
        if self.directory is not None:
            os.close(self.directory); self.directory = None

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        self.close()
