# SPDX-License-Identifier: GPL-3.0-or-later
"""Checkpoint and reattach fixed private DNS resources by native identity."""
from dataclasses import asdict
import os
from pathlib import Path
import stat

from .credentials import LocalAccounts
from .dns import ResolverFiles
from .journal import JournalRetained
from .journal_dns_record import seed,validate_dns
from .journal_network import JournalNetwork,offline,receipt,recover_networks,restore_network
from .logind import Sessions
from .services import ResolverServices,ServiceRetained,UnitIdentity
from .storage import trusted_directory


class ServiceExited(ProcessLookupError,JournalRetained):
    """An exit without captured stop intent never authorizes cleanup.

    Session reconciliation still handles this as an ordinary missing process.
    """


def runtime_paths(files,role):
    if role == "activation":
        return ("/run/karyo-activation-bus-" + files.plan.spec.token,)
    if role == "dns-forwarder":
        return ()
    paths=files.plan.runtime_paths
    return (paths[1],) if role=="bus" else (paths[0],paths[2])


def runtime_identity(path,uid,gid,*,mode=0o750):
    parent=trusted_directory(Path(path).parent)
    try:
        fd=os.open(Path(path).name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent)
    finally:os.close(parent)
    try:
        info=os.fstat(fd)
        if info.st_uid!=uid or info.st_gid!=gid or stat.S_IMODE(info.st_mode)!=mode:
            raise JournalRetained("Private DNS runtime directory ownership changed")
        return [info.st_dev,info.st_ino]
    finally:os.close(fd)


def file_receipt(files):
    files.verify()
    return {"directory":list(files.identity),"files":{name:list(value[:2]) for name,value in files.captured.items()}}


def unit_receipt(files,role,unit):
    unit.verify()
    return _verified_receipt(files, role, unit)


def _verified_receipt(files, role, unit):
    namespace=os.stat("/proc/"+str(unit.identity.pid)+"/ns/net")
    expected=files.network.identity if role in ("resolver", "dns-forwarder", "activation") else None
    if role=="bus":
        info=os.stat("/proc/1/ns/net");expected=(info.st_dev,info.st_ino)
    if (namespace.st_dev,namespace.st_ino)!=expected:
        raise JournalRetained("Private DNS unit network context changed")
    gid, mode = (0, 0o700) if role == "activation" else (files.plan.gid, 0o750)
    return {"invocation":unit.identity.invocation,"pid":unit.identity.pid,"start":unit.identity.start,
        "exe":list(unit.executable),"namespace":list(expected),
        "runtime":[runtime_identity(path,unit.uid,gid,mode=mode) for path in runtime_paths(files,role)]}


def restore_files(network,dns,accounts):
    files=ResolverFiles(network,seed(dns["seed"]),accounts,service_view=dns.get("view","resolver"))
    if files.plan.gid!=dns["gid"] or files.plan.service_uid!=dns["service_uid"]:
        raise JournalRetained("The private DNS service/profile identity changed")
    proof=dns["files"];removing=dns["pending"]=="files-remove"
    try:files.fd=trusted_directory(files.plan.config)
    except FileNotFoundError:
        if not removing or any(os.path.lexists(p) for p in files.plan.runtime_paths):
            raise JournalRetained("Private DNS configuration disappeared unexpectedly")
        files.closed=True
        return files
    try:
        info=os.fstat(files.fd);files.identity=info.st_dev,info.st_ino
        if list(files.identity)!=proof["directory"]:
            raise JournalRetained("Private DNS configuration directory was replaced")
        names=set(os.listdir(files.fd))
        if names-set(proof["files"]) or not removing and names!=set(proof["files"]):
            raise JournalRetained("Private DNS configuration contents changed")
        files.captured={name:(*proof["files"][name],files.plan.files()[name]) for name in names}
        files.verify(complete=not removing)
        return files
    except BaseException:
        os.close(files.fd);files.fd=None
        raise


def process_gone(pid,start):
    try:text=Path("/proc",str(pid),"stat").read_text()
    except (FileNotFoundError,ProcessLookupError):return True
    unused,separator,values=text.rpartition(") ")
    fields=values.split()
    if not separator or len(fields)<20 or not fields[19].isdigit():
        raise JournalRetained("Invalid DNS process exit identity")
    return int(fields[19])!=start


def restore_unit(files,role,unit,proof,removing):
    if proof is None:
        if unit.info()["LoadState"]!="not-found" or any(os.path.lexists(p) for p in runtime_paths(files,role)):
            raise JournalRetained("An unrecorded DNS service or runtime exists")
        unit.closed=True
        return
    unit.identity=UnitIdentity(proof["invocation"],proof["pid"],"/system.slice/"+unit.name,proof["start"])
    unit.executable=tuple(proof["exe"]);unit.attempted=True
    rows=unit.info()
    if removing and process_gone(proof["pid"],proof["start"]):
        if (rows["ControlGroup"] or rows["MainPID"] != "0" or rows["ActiveState"] not in {"inactive", "failed"}
                or rows["LoadState"] != "not-found" and (
                    rows["Transient"] != "yes" or rows["InvocationID"] != proof["invocation"])):
            raise JournalRetained("Stopped DNS unit identity changed or its cgroup remains")
        if any(os.path.lexists(p) for p in runtime_paths(files,role)):
            raise JournalRetained("A stopped DNS service retained runtime objects")
        unit.closed=True
        return
    try:
        try:
            unit.pidfd=unit.process.open(proof["pid"])
            if unit_receipt(files,role,unit)!=proof:
                raise JournalRetained("Private DNS service receipt changed")
        except (FileNotFoundError,ProcessLookupError,ServiceRetained) as error:
            if unit.pidfd is None or unit.process.exited(unit.pidfd) or process_gone(proof["pid"],proof["start"]):
                raise ServiceExited("Private DNS service exited before its retirement was captured: "+unit.name) from error
            raise
    except BaseException:
        if unit.pidfd is not None:unit.process.close(unit.pidfd);unit.pidfd=None
        raise


class JournalDNS:
    def __init__(self,journal,network,files,services):
        self.journal,self.network=journal,network
        self.files,self.services=files,services
        self.token=network.token
        self.transports = {}
        self.inner_service = self.activation = None
        role = getattr(files.plan, 'transport', '')
        self.key = role + '_dns' if role in ('inner', 'outer') else 'dns'

    def start_transports(self):
        if self.files.plan.service_view != 'chain-applications' or self.transports:
            raise JournalRetained('Expected unused protected transport services')
        from .dns import DNSSeed
        for role in ('outer', 'inner'):
            self.transports[role] = JournalDNS.start(
                self.journal, self.network, DNSSeed(None, ()), accounts=self.files.accounts,
                service_view='chain-' + role)

    def start_inner(self, path, digest):
        from .chain_inner import InnerService
        self.verify_transports()
        if self.inner_service is not None:
            raise JournalRetained('An inner transport is already running')
        self.inner_service = InnerService.start(self.transports['inner'], path, digest)
        self.start_activation()

    def start_activation(self):
        from .chain_activation import ActivationBus
        self.verify_transports()
        self.activation = ActivationBus.start(self.transports['outer'])

    def verify_transports(self):
        record = self.journal.record(self.token)
        if set(self.transports) != {'outer', 'inner'} or not {'outer_dns', 'inner_dns'} <= record.keys():
            raise JournalRetained('Incomplete transport resolver inventory')
        for role, observer in self.transports.items():
            value = record[role + '_dns']
            if (observer.network is not self.network or observer.key != role + '_dns'
                    or value['pending'] is not None or value['files'] != file_receipt(observer.files)):
                raise JournalRetained('Lost the captured transport resolver')
            observer.services.verify()
            for name in ('bus', 'resolver'):
                if value[name] != _verified_receipt(observer.files, name, getattr(observer.services, name)):
                    raise JournalRetained('Transport DNS process changed')

        if 'inner_service' in record or self.inner_service is not None:
            if self.inner_service is None or self.inner_service.owner is not self.transports['inner']:
                raise JournalRetained('Lost the captured inner transport')
            self.inner_service.verify()
        if 'activation_bus' in record or self.activation is not None:
            if self.activation is None or self.activation.outer is not self.transports['outer']:
                raise JournalRetained('Missing outer activation bus')
            self.activation.verify()

    def _close_transports(self):
        for role in ('inner', 'outer'):
            if role + '_dns' not in self.journal.record(self.token):
                continue
            if not self.network.network.retired:
                raise JournalRetained('Retire the gateway before releasing transport resolvers')
            if role not in self.transports:
                self.transports[role] = JournalDNS.restore_observers(
                    self.journal, self.network, accounts=self.files.accounts, transport=role)
            if role == 'inner' and 'inner_service' in self.journal.record(self.token):
                # Recover even after an unexpected daemon exit. A stale
                # observer may still have the original process descriptor.
                from .chain_inner import InnerService
                if self.inner_service is not None:
                    self.inner_service.scope.release_handles()
                    self.inner_service = None
                observed = InnerService.restore(self.transports[role])
                try:
                    observed.close()
                finally:
                    observed.scope.release_handles()
            if role == 'outer' and 'activation_bus' in self.journal.record(self.token):
                from .chain_activation import ActivationBus
                if self.activation is not None:
                    self.activation.release_handles()
                    self.activation = None
                bus = ActivationBus.restore(self.transports[role])
                try:
                    bus.close()
                finally:
                    bus.release_handles()
            self.transports[role].close()
            self.transports.pop(role).release_handles()

    def update(self,**values):
        before=self.journal.record(self.token)
        dns=dict(before[self.key],**values)
        self.journal.change(before,dict(before, **{self.key: dns}))

    def before_start(self,role):
        self.update(pending=role+"-start")

    def after_start(self,role):
        unit=getattr(self.services,role)
        self.update(pending=None,**{role:unit_receipt(self.files,role,unit)})

    def before_stop(self,role):
        dns=self.journal.record(self.token)[self.key]
        if dns[role]!=unit_receipt(self.files,role,getattr(self.services,role)):
            raise JournalRetained("The captured DNS service changed before shutdown")
        self.update(pending=role+"-stop")

    def after_stop(self,role):
        self.update(pending=None,**{role:None})

    @classmethod
    def start(cls,journal,network,physical_seed,*,accounts=None,service_view="resolver"):
        accounts=LocalAccounts() if accounts is None else accounts
        before=journal.record(network.token)
        role = service_view.removeprefix('chain-') if service_view in ('chain-outer', 'chain-inner') else None
        key = 'dns' if role is None else role + '_dns'
        if (key in before or before["pending"] is not None or before["network"]!=receipt(network.network)
                or asdict(accounts.by_uid(network.network.spec.uid))!=before["account"]):
            raise JournalRetained("DNS startup requires its captured current network and account")
        if role is not None:
            from .vpn_chain_uplink import TransportNetwork
            if 'vpn_chain' not in before or 'dns' not in before or 'session' in before:
                raise JournalRetained('Transport DNS requires a prepared application network')
            network.applications(before)
            target = TransportNetwork(network.network, role)
        else:
            target = network.applications(before) if 'vpn_chain' in before else network.network
        files=ResolverFiles(target,physical_seed,accounts,service_view=service_view)
        dns={"seed":asdict(physical_seed),"gid":files.plan.gid,"service_uid":files.plan.service_uid,
             "pending":"files-create","files":None,"bus":None,"resolver":None}
        if service_view != "resolver":dns["view"] = service_view
        # asdict preserves tuples; journal publication canonicalizes JSON lists.
        import json
        dns=json.loads(json.dumps(dns))
        journal.change(before,dict(before, **{key: dns}))
        services=ResolverServices(files);scope=cls(journal,network,files,services)
        try:
            files.create();scope.update(pending=None,files=file_receipt(files))
            services.start(before=scope.before_start,after=scope.after_start)
            return scope
        except BaseException:
            scope.release_handles()
            raise

    @classmethod
    def restore_observers(cls,journal,network,*,accounts=None,transport=None):
        if transport not in (None, 'inner', 'outer'):
            raise ValueError('Unknown DNS role')
        record = journal.record(network.token)
        dns = record['dns' if transport is None else transport + '_dns']
        applications = record['vpn_chain']['proof']['domains'][transport or 'apps'] if 'vpn_chain' in record else None
        validate_dns(dns,network.network.spec,record["account"]["gid"],
                     routing='refresh' in record.get('forwarding',{}), applications=applications, transport=transport)
        if dns["pending"] in {"files-create","bus-start","resolver-start"}:
            raise JournalRetained("An unacknowledged DNS creation requires review")
        if transport:
            from .vpn_chain_uplink import TransportNetwork
            target = TransportNetwork(network.network, transport, draining=True)
        else:
            target = network.applications(record, recovery=True) if applications is not None else network.network
        files=restore_files(target,dns,LocalAccounts() if accounts is None else accounts)
        services=ResolverServices(files);scope=cls(journal,network,files,services)
        try:
            for role in ("bus","resolver"):
                restore_unit(files,role,getattr(services,role),dns[role],dns["pending"]==role+"-stop")
            return scope
        except BaseException:
            scope.release_handles()
            raise

    @classmethod
    def restore(cls,journal,network,*,accounts=None):
        scope=cls.restore_observers(journal,network,accounts=accounts)
        try:
            resolver=scope.services.resolver
            expected=set() if resolver.closed else {str(resolver.identity.pid)}
            target=scope.files.network
            consumers=target._ip("netns","pids",target.name).splitlines()
            if set(consumers)-expected:
                raise JournalRetained("Unknown private DNS namespace consumers remain")
            return scope
        except BaseException:
            scope.release_handles()
            raise

    def close(self):
        if {"session", "main_login", "provider", "network_service", "host_bus", "host_network_policy", "chain_dns"} & self.journal.record(self.token).keys():
            raise JournalRetained("The profile session and provider must close before private DNS")
        if self.key == 'dns':
            from .dns_refresh import cancel_refresh
            cancel_refresh(self)
            if 'outer_dns' in self.journal.record(self.token):
                self._close_transports()
        elif not self.network.network.retired:
            raise JournalRetained('Transport DNS still belongs to a live gateway')
        dns=self.journal.record(self.token)[self.key]
        if dns["pending"] in {"files-create","bus-start","resolver-start"}:
            raise JournalRetained("An unacknowledged DNS creation requires review")
        for role in ("resolver","bus"):
            if dns["pending"]==role+"-stop" and getattr(self.services,role).closed:
                self.after_stop(role)
        if not self.files.closed:
            removing=dns["pending"]=="files-remove"
            self.files.verify(complete=not removing)
            self.services.close(before=self.before_stop,after=self.after_stop)
            self.update(pending="files-remove")
            self.files.close()
        before=self.journal.record(self.token)
        updated=dict(before);updated.pop(self.key)
        self.journal.change(before,updated)

    def release_handles(self):
        # Detaching observers is never permission to destroy native resources.
        if self.activation is not None:
            self.activation.release_handles()
        if self.inner_service is not None:
            self.inner_service.scope.release_handles()
        for scope in self.transports.values():
            scope.release_handles()
        for unit in (self.services.resolver,self.services.bus):
            if unit.pidfd is not None:unit.process.close(unit.pidfd);unit.pidfd=None
        if self.files.fd is not None:os.close(self.files.fd);self.files.fd=None


def _references(record,other):
    source,account=record["source"],other["account"]
    return source is not None and (source["uid"]==account["uid"] or source["name"]==account["name"])


def _pending_policy(record):
    return record.get("host_network_policy", {}).get("pending") is not None


def retained_contexts(records,failed):
    """Expand failed contexts over everything their recovery is coupled to.

    Journaled source logins couple contexts in both directions. All host-network
    policies share one bus reload, so retiring another policy would also apply
    the unacknowledged policy mutation of a retained context.
    """
    held=set(failed)
    while True:
        rows=[r for r in records if r["token"] in held]
        reload=any(_pending_policy(r) for r in rows)
        coupled={r["token"] for r in records if r["token"] not in held and (
            reload and "host_network_policy" in r
            or any(_references(r,other) or _references(other,r) for other in rows))}
        if not coupled:return held
        held|=coupled


def recover_profiles(journal,store,*,accounts=None,sessions=None,command=None,exclude=(),network_service_state_root=None):
    """Retire offline contexts layer by layer, then report any retained one.

    A JournalRetained failure stops its own and every coupled context for all
    later layers; only unrelated contexts continue. Native resources, units and
    receipts are named per context. Any other error still stops all recovery.
    """
    accounts=LocalAccounts() if accounts is None else accounts
    sessions=Sessions() if sessions is None else sessions
    excluded,held,failures=set(exclude),set(),[]
    records=[r for r in journal.snapshot()["profiles"] if r["token"] not in excluded]
    if any("session" in r or "main_login" in r for r in records):
        raise JournalRetained("A captured session requires its own controller reconciliation")

    def phase(recover, **options):
        records = journal.snapshot()["profiles"]
        tokens = {r["token"] for r in records}
        if recover is recover_host_network_policies:
            # A reload affects every policy. Resolve a pending change first,
            # even if it comes last in the journal. Never apply another
            # owner's unconfirmed change as a side effect of cleanup.
            records.sort(key=_pending_policy, reverse=True)
            pending = {r["token"] for r in records if _pending_policy(r)}
            if len(pending) > 1 or pending & excluded:
                affected = {r["token"] for r in records if "host_network_policy" in r}
                if affected - excluded - held:
                    held.update(retained_contexts(records, affected))
                    failures.append(JournalRetained("Shared policy reload needs reconciliation"))
        for record in records:
            token = record["token"]
            if token in excluded or token in held:
                continue
            try:
                recover(journal, store, accounts=accounts, sessions=sessions, command=command,
                        exclude=tokens - {token}, **options)
            except JournalRetained as error:
                # Check the journal again before touching another context.
                # A failure may itself have left a policy change in progress.
                current = journal.snapshot()["profiles"]
                held.update(retained_contexts(current, held | {token}))
                failures.append(error)
            except Exception as error:
                for failure in failures:
                    error.add_note("Also retained: " + str(failure))
                raise

    from .journal_chain import recover_chains
    from .optional_provider import recover_providers
    from .provider_state import STATE_ROOT
    from .journal_network_service import recover_network_services
    from .journal_host_bus import recover_host_buses
    from .host_network_policy import recover_host_network_policies
    from .journal_forwarding import recover_forwarding
    from .cold_network import recover_cold
    state_root = STATE_ROOT if network_service_state_root is None else network_service_state_root
    phase(recover_chains)
    phase(recover_host_buses)
    phase(recover_host_network_policies)
    phase(recover_providers,network_service_state_root=state_root)
    phase(recover_network_services,state_root=state_root)
    phase(recover_dns)
    phase(recover_forwarding)
    phase(recover_cold)
    phase(recover_networks)
    if failures:
        for failure in failures[1:]:
            failures[0].add_note("Also retained: " + str(failure))
        raise failures[0]


def recover_dns(journal,store,*,accounts,sessions,command=None,exclude=()):
    records=[r for r in journal.snapshot()["profiles"] if r["token"] not in exclude]
    for record in records:
        # Session records can already have been removed before a controller
        # restart. Finish encrypted-home retirement while the network receipt
        # still retains the captured account; never retire it on a busy key.
        with store.locked():
            account = accounts.by_uid(record["account"]["uid"])
            if store.settings(account.name).home_encryption == "fscrypt":
                if asdict(account) != record["account"]:
                    raise JournalRetained("The encrypted workspace account changed")
                offline(account, accounts, sessions)
                from .encrypted_home import EncryptedHomes, HomeBusy
                try:
                    EncryptedHomes().close(account)
                except HomeBusy:
                    raise JournalRetained("Encrypted workspace storage remains busy; retain its receipt") from None
        if "dns" not in record:continue
        with store.locked():
            offline(accounts.by_uid(record["account"]["uid"]),accounts,sessions)
            if asdict(accounts.by_uid(record["account"]["uid"]))!=record["account"]:
                raise JournalRetained("The journal DNS desktop account changed")
            network=restore_network(store,record,command,require_empty=False)
            if network is None:raise JournalRetained("DNS requires its still-pinned network")
            scope=None
            try:
                wrapped=JournalNetwork(journal,network)
                scope=JournalDNS.restore(journal,wrapped,accounts=accounts)
                scope.close()
                if not {'forwarding','cold_network'} & journal.record(wrapped.token).keys():wrapped.close()
            finally:
                if scope is not None:scope.release_handles()
                if network.fd is not None:os.close(network.fd);network.fd=None
