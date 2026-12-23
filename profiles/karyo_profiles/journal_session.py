# SPDX-License-Identifier: GPL-3.0-or-later
"""Own and reattach the prepared manager plus a fixed graphical PAM session."""
from dataclasses import asdict
import os
import sys
from pathlib import Path
import time

from .consoles import reserve_console
from .credentials import LocalAccounts
from .graphical import GraphicalIdentity,GraphicalSession,GraphicalRetained
from .journal import JournalRetained
from .journal_dns import JournalDNS,recover_profiles
from .journal_network import JournalNetwork,restore_network,offline
from .optional_provider import restore_optional,restore_offline_services
from .runtime_services import refresh_network_service, restore_network_service, retire_network_service
from .journal_network_service import NetworkServicePending
from .journal_host_bus import JournalHostBus, HostBusPending
from .journal_session_record import owner,validate_session
from .logind import Sessions
from .services import UnitIdentity, program_identity
from .storage import trusted_directory
from .user_manager import UserManagerScope, ManagerPending
from .worker_errors import WorkerPending


def manager_receipt(manager):
    manager.guard();manager.verify_file();manager.verify_policy(manager.info())
    live=None
    if manager.identity is not None:
        manager.verify()
        value=manager.identity
        live={"invocation":value.invocation,"pid":value.pid,"start":value.start,"exe":list(manager.executable),
              "login":asdict(manager.login),"manager_login":asdict(manager.manager_login)}
    return {"directory":list(manager.directory_identity),"file":list(manager.file_identity),
            "dropins":sorted(manager.initial_dropins),"live":live}


def graphical_receipt(graph):
    graph.verify();value=graph.identity
    return {"invocation":value.invocation,"pid":value.pid,"start":value.start,"login":asdict(value.login),
            "scope_invocation":value.scope_invocation,"vt":graph.vt,"waiter":list(graph.waiter),
            "compositor":list(graph.compositor),"entered":graph.entered}


def restore_manager(files,proof,*,provider=False,catalog=False,login_services=("karyo-desktop",),allow_starting=False,host_bus=False,network_client=False,stock_clients=False):
    manager=UserManagerScope(files,provider=provider,catalog=catalog,host_bus=host_bus,network_client=network_client,stock_clients=stock_clients)
    manager.initial_dropins=frozenset(proof["dropins"])
    manager.directory_identity=tuple(proof["directory"]);manager.file_identity=tuple(proof["file"])
    try:
        manager.fd=trusted_directory(manager.directory);manager.created=True
        info=os.fstat(manager.fd)
        if (info.st_dev,info.st_ino)!=manager.directory_identity:
            raise JournalRetained("The captured manager directory was replaced")
        manager.verify_file();manager.verify_policy(manager.info())
        live=proof["live"]
        if live is not None:
            cgroup="/user.slice/user-"+str(manager.account.uid)+".slice/"+manager.name+"/init.scope"
            manager.identity=UnitIdentity(live["invocation"],live["pid"],cgroup,live["start"])
            manager.executable=tuple(live["exe"])
            manager.login=owner(live["login"],manager.account,login_services=login_services)
            manager.manager_login=owner(live["manager_login"],manager.account,manager=True)
            manager.pidfd=manager.process.open(live["pid"])
            manager.verify()
        elif not allow_starting and (not manager.inactive(manager.info()) or manager.sessions.owners(manager.account.uid)):
            raise JournalRetained("The prepared journal manager unexpectedly started")
        return manager
    except BaseException:
        if manager.pidfd is not None:manager.process.close(manager.pidfd);manager.pidfd=None
        if manager.fd is not None:os.close(manager.fd);manager.fd=None
        raise


def restore_graph(manager,proof,*,host_bus=None):
    graph=GraphicalSession(manager,host_bus=host_bus)
    login=owner(proof["login"],manager.account)
    cgroup="/user.slice/user-"+str(manager.account.uid)+".slice/"+login.scope
    graph.identity=GraphicalIdentity(proof["invocation"],proof["pid"],proof["start"],login,
                                     proof["scope_invocation"],cgroup)
    graph.invocation,graph.pid,graph.vt=proof["invocation"],proof["pid"],proof["vt"]
    graph.waiter,graph.compositor=tuple(proof["waiter"]),tuple(proof["compositor"])
    graph.attempted=True;graph.entered=proof["entered"]
    try:
        graph.pidfd=graph.process.open(graph.pid);graph.verify()
        current=graph.sessions.get(login.id)
        if (current is None or current.uid!=manager.account.uid or current.name!=manager.account.name or current.vt!=graph.vt):
            raise JournalRetained("The captured graphical login changed")
        deadline=time.monotonic()+2
        while True:
            if graph.compositor_ready():
                graph.entered=True
                break
            if graph.waiting():break
            if time.monotonic()>=deadline:raise JournalRetained("The captured session executable is not a trusted entry or compositor")
            time.sleep(.05)
        expected=os.stat("/run/"+manager.files.plan.runtime_name)
        mounted=os.stat("/proc/"+str(graph.pid)+"/root/run/systemd/resolve")
        if (expected.st_dev,expected.st_ino)!=(mounted.st_dev,mounted.st_ino):
            raise JournalRetained("The graphical resolver mount identity changed")
        return graph
    except BaseException:
        if graph.pidfd is not None:graph.process.close(graph.pidfd);graph.pidfd=None
        raise


def stat_start(pid):
    text=Path("/proc",str(pid),"stat").read_text()
    unused,separator,tail=text.rpartition(") ");fields=tail.split()
    if not separator or len(fields)<20 or not fields[19].isdigit():
        raise JournalRetained("Invalid namespace consumer process identity")
    return int(fields[19])


def _consumer_network(scope):
    """The forwarding uplink never represents the graphical application's namespace."""
    from .journal_forwarder import JournalForwarder
    from .vpn_chain_uplink import ApplicationNetwork, ChainUplink

    owner = scope.network.network
    forwarder = getattr(scope, 'chain_forwarder', None)
    if not isinstance(owner, ChainUplink):
        if forwarder is not None:
            raise JournalRetained('Unexpected chain DNS observer')
        return owner, None
    target = scope.dns.files.network
    if (not isinstance(target, ApplicationNetwork) or target.owner is not owner
            or not isinstance(forwarder, JournalForwarder) or forwarder.dns is not scope.dns
            or scope.host_bus is not None and (scope.host_bus.dns is not scope.dns
                                              or scope.host_bus.scope.unit.closed)):
        raise JournalRetained('Missing application network services')
    if scope.host_bus is None:
        record = scope.journal.record(scope.token)
        if 'host_network_policy' not in record or 'bus_view' in record['session']:
            raise JournalRetained('Missing application host policy')
        from .host_network_policy import verify_host_network_policy
        verify_host_network_policy(scope.journal, owner, accounts=scope.dns.files.accounts,
                                   sessions=scope.manager.sessions)
    scope.dns.verify_transports()
    forwarder.verify()
    return target, forwarder


def verify_namespace_consumers(scope, roots, verify):
    """Inspect the captured login/manager cgroups without inventing a launcher."""
    verify()
    target, forwarder = _consumer_network(scope)
    if forwarder is not None:
        roots += (forwarder.unit.identity.cgroup,)
    workers = getattr(scope,'workers',None)
    if workers is not None:roots += workers.consumer_roots()
    from .journal_network_service import JournalNetworkService
    resolver=scope.dns.services.resolver.identity.pid
    for observer in (scope.provider, getattr(scope, 'network_service', None), getattr(scope, 'host_bus', None)):
        if observer is not None and not observer.scope.unit.closed:
            observer.verify()
            roots += (observer.scope.unit.identity.cgroup,)
            if isinstance(observer, JournalNetworkService):roots += observer.stock_roots()
    deadline=time.monotonic()+5
    for attempt in range(3):
        try:
            values=target._ip("netns","pids",target.name).splitlines()
            for value in values:
                if not value.isdecimal() or str(int(value))!=value or int(value)<=1:
                    raise JournalRetained("Invalid private namespace process inventory")
                pid=int(value)
                if pid == resolver:continue
                fd=os.pidfd_open(pid)
                try:
                    import select
                    if select.select([fd],[],[],0)[0]:raise ProcessLookupError()
                    start=stat_start(pid)
                    rows=Path("/proc",value,"cgroup").read_text().splitlines()
                    namespace=os.stat("/proc/"+value+"/ns/net")
                    if (len(rows)!=1 or not rows[0].startswith("0::") or not any(rows[0][3:]==p
                            or rows[0][3:].startswith(p+"/") for p in roots)
                            or (namespace.st_dev,namespace.st_ino)!=target.identity):
                        raise JournalRetained("A private namespace consumer is outside captured session scopes")
                    if stat_start(pid)!=start or select.select([fd],[],[],0)[0]:raise ProcessLookupError()
                finally:os.close(fd)
            verify()
            for observer in (scope.provider, getattr(scope, 'network_service', None), getattr(scope, 'host_bus', None)):
                if observer is not None and not observer.scope.unit.closed:observer.verify()
            if workers is not None:workers.consumer_roots()
            if forwarder is not None:
                current, observer = _consumer_network(scope)
                if current is not target or observer is not forwarder:
                    raise JournalRetained('Application services changed during consumer inspection')
            return
        except (FileNotFoundError,ProcessLookupError):
            if attempt==2 or time.monotonic()>=deadline:raise JournalRetained("Namespace process churn did not settle") from None



class JournalSession:
    def __init__(self,journal,dns,manager,graph=None,*,forwarding=None,provider=None,network_service=None,host_bus=None):
        self.journal,self.dns,self.manager,self.graph=journal,dns,manager,graph
        self.network=dns.network;self.token=dns.token
        self.forwarding,self.provider=forwarding,provider
        self.network_service = network_service
        self.chain_forwarder = None
        self.host_bus = host_bus
        self.closed = False
        from .worker_collection import WorkerCollection
        self.workers = WorkerCollection(self).restore()
        self.outer_client = None

    def update(self,**values):
        before=self.journal.record(self.token)
        self.journal.change(before,dict(before,session=dict(before["session"],**values)))

    @classmethod
    def start(cls,journal,dns,*,host_bus=False,chain_forwarder=None):
        scope = cls.prepare(journal, dns, host_bus=host_bus, chain_forwarder=chain_forwarder)
        try:
            if chain_forwarder is not None:
                _consumer_network(scope)
                if scope.host_bus is not None:
                    scope.host_bus.verify()
            scope.graph = GraphicalSession(scope.manager, host_bus=scope.host_bus)
            with reserve_console(scope.manager.network.store) as console:
                scope.graph.start(console)
                scope.update(pending=None, manager=manager_receipt(scope.manager),
                             graphical=graphical_receipt(scope.graph))
            return scope
        except BaseException:
            scope.release_handles()
            raise

    @classmethod
    def prepare(cls, journal, dns, *, host_bus=False, chain_forwarder=None):
        from .journal_forwarder import JournalForwarder
        from .journal_chain import JournalChainNetwork
        record=journal.record(dns.token)
        if 'vpn_chain' in record:
            if (not isinstance(dns.network, JournalChainNetwork) or host_bus == ('host_network_policy' in record)
                    or not isinstance(chain_forwarder, JournalForwarder)
                    or chain_forwarder.journal is not journal or chain_forwarder.dns is not dns
                    or 'entry' in record or 'host_bus' in record):
                raise JournalRetained('A chained child needs its own DNS and one host bus policy')
            dns.verify_transports()
            chain_forwarder.verify()
        elif chain_forwarder is not None or isinstance(dns.network, JournalChainNetwork):
            raise JournalRetained('Unexpected gateway on an ordinary child')

        if "session" in record or record["dns"]["pending"] is not None:
            raise JournalRetained("Session startup requires its acknowledged DNS resources")
        dns.services.verify()
        if type(host_bus) is not bool:raise ValueError('The child host-bus view must be explicit')
        if host_bus:program_identity('/usr/bin/xdg-dbus-proxy')
        from .journal_forwarding import JournalForwarding
        forwarding=JournalForwarding.restore(journal,dns.network) if "forwarding" in record and 'cold_network' not in record else None
        network_client=record.get('network_service',{}).get('clients',False)
        manager=UserManagerScope(dns.files,provider="provider" in record,catalog="provider" in record,host_bus=host_bus,network_client=network_client,stock_clients=network_client)
        scope=cls(journal,dns,manager,forwarding=forwarding)
        scope.chain_forwarder = chain_forwarder
        try:
            scope.provider=restore_optional(journal,dns)
            scope.network_service = restore_network_service(journal, dns)
            session={"pending":"manager-prepare","manager":None,"graphical":None}
            if "provider" in record: session["catalog"]="external"
            if host_bus:session['bus_view']='host-proxy'
            if network_client:session.update(network_client=True,stock_clients=True)
            journal.change(record,dict(record,session=session))
            manager.prepare()
            scope.update(pending=None,manager=manager_receipt(manager))
            scope.update(pending="login-start")
            if host_bus:scope.host_bus=JournalHostBus.start(journal,dns)
            return scope
        except BaseException:
            scope.release_handles()
            raise

    @classmethod
    def restore(cls,journal,store,record,*,accounts=None):
        accounts=LocalAccounts() if accounts is None else accounts
        account=accounts.by_uid(record["account"]["uid"])
        if asdict(account)!=record["account"]:raise JournalRetained("The journal session account changed")
        value=record["session"];validate_session(value,account)
        if value["pending"] not in {None,"enter"} or value["graphical"] is None:
            raise JournalRetained("An incomplete session transition requires reconciliation")
        network=restore_network(store,record,require_empty=False)
        if network is None:raise JournalRetained("The live session lost its namespace")
        dns=None;manager=None;graph=None;provider=None;network_service=None;host_bus=None
        try:
            wrapped=JournalNetwork(journal,network)
            dns=JournalDNS.restore_observers(journal,wrapped,accounts=accounts)
            provider=restore_optional(journal,dns)
            network_service = restore_network_service(journal, dns)
            if 'host_bus' in record:host_bus=JournalHostBus.restore(journal,dns)
            manager=restore_manager(dns.files,value["manager"],provider=provider is not None,catalog="catalog" in value,
                                    host_bus='bus_view' in value,network_client=value.get('network_client',False),stock_clients=value.get('stock_clients',False))
            graph=restore_graph(manager,value["graphical"],host_bus=host_bus)
            from .journal_forwarding import JournalForwarding
            forwarding=JournalForwarding.restore(journal,wrapped) if "forwarding" in record and 'cold_network' not in record else None
            scope=cls(journal,dns,manager,graph,forwarding=forwarding,provider=provider,network_service=network_service,host_bus=host_bus)
            if "refresh" in record["dns"]:
                from .dns_refresh import refresh_dns
                refresh_dns(dns,forwarding=forwarding)
            scope.verify_consumers()
            if value["pending"]=="enter" or value["graphical"]["entered"]!=graph.entered:
                scope.update(pending=None,graphical=graphical_receipt(graph))
            journal.known.add(record["token"])
            return scope
        except BaseException:
            if provider is not None:provider.release_handles()
            if network_service is not None:network_service.release_handles()
            if host_bus is not None:host_bus.release_handles()
            if graph is not None and graph.pidfd is not None:graph.process.close(graph.pidfd);graph.pidfd=None
            if manager is not None:
                if manager.pidfd is not None:manager.process.close(manager.pidfd);manager.pidfd=None
                if manager.fd is not None:os.close(manager.fd);manager.fd=None
            if dns is not None:dns.release_handles()
            if network.fd is not None:os.close(network.fd);network.fd=None
            raise

    def verify_anchors(self):
        self.manager.verify();self.graph.verify();self.dns.services.verify()
        if 'host_network_policy' in self.journal.record(self.token):
            from .host_network_policy import HostNetworkPolicy
            policy=HostNetworkPolicy.restore(self.journal,self.network.network,
                accounts=self.dns.files.accounts,sessions=self.manager.sessions)
            try:policy.verify()
            finally:policy.release_handles()
        if self.forwarding is not None:self.forwarding.verify()
        from .cold_network import verify_cold
        verify_cold(self.journal, self.network)
        if self.host_bus is not None:self.host_bus.verify()
        self.network_service = refresh_network_service(self.journal, self.dns, self.network_service)
        if self.network_service is not None and not self.network_service.scope.unit.closed:self.network_service.verify()
        from .optional_provider import refresh_optional
        self.provider = refresh_optional(self.journal, self.dns, self.provider)
        if self.provider is not None:self.provider.verify()

    def verify_consumers(self):
        roots = (self.graph.identity.cgroup,
                 self.manager.identity.cgroup.removesuffix("/init.scope"),
                 "/system.slice/" + self.graph.name)
        verify_namespace_consumers(self, roots, self.verify_anchors)

    def enter(self,caller,*,reauthorize=None):
        self.verify_consumers()
        self.update(pending="enter")
        result=self.graph.enter(caller,reauthorize=reauthorize)
        self.update(pending=None,graphical=graphical_receipt(self.graph))
        return result

    def close(self):
        if self.closed:return
        if self.chain_forwarder is not None:
            self.network.network.retire()
            if self.outer_client is not None:
                self.outer_client.close()
        from .host_network_policy import retire_host_network_policy
        if 'session' not in self.journal.record(self.token):
            retire_host_network_policy(self.journal,self.network.network,
                accounts=self.dns.files.accounts,sessions=self.manager.sessions)
            self.closed=True
            return
        if self.graph is not None and not self.graph.closed:
            self.update(pending="login-close")
            self.graph.close()
            self.update(pending="manager-close",graphical=None)
        self.update(pending="manager-close")
        if self.host_bus is not None:
            from .user_manager import ManagerPending
            if not self.manager.inactive(self.manager.info()) or self.manager.sessions.owners(self.manager.account.uid):
                raise ManagerPending('Waiting for the captured child manager before proxy retirement')
            self.host_bus.release_handles()
            self.host_bus=JournalHostBus.restore(self.journal,self.dns)
            self.host_bus.close(sessions=self.manager.sessions)
            self.host_bus.release_handles();self.host_bus=None
        self.workers.close()
        self.manager.close()  # ManagerPending is natural logind lifetime, never user@stop.
        before=self.journal.record(self.token);updated=dict(before);updated.pop("session")
        self.journal.change(before,updated)
        retire_host_network_policy(self.journal,self.network.network,
            accounts=self.dns.files.accounts,sessions=self.manager.sessions)
        self.closed = True

    def release_handles(self):
        if self.outer_client is not None:
            self.outer_client.release_handles()
        self.workers.release_handles()
        if self.chain_forwarder is not None:
            self.chain_forwarder.release_handles()
            self.network.release_domains()
        if self.provider is not None:self.provider.release_handles()
        if self.network_service is not None:self.network_service.release_handles()
        if self.host_bus is not None:self.host_bus.release_handles()
        if self.graph is not None and self.graph.pidfd is not None:self.graph.process.close(self.graph.pidfd);self.graph.pidfd=None
        if self.manager.pidfd is not None:self.manager.process.close(self.manager.pidfd);self.manager.pidfd=None
        if self.manager.fd is not None:os.close(self.manager.fd);self.manager.fd=None
        self.dns.release_handles()
        if self.network.network.fd is not None:os.close(self.network.network.fd);self.network.network.fd=None


def recover_prepared_session(journal,store,record,*,accounts=None,sessions=None):
    """Remove a fully captured offline preparation; never adopt a partial GUI."""
    accounts=LocalAccounts() if accounts is None else accounts
    sessions=Sessions() if sessions is None else sessions
    account=accounts.by_uid(record["account"]["uid"])
    if asdict(account)!=record["account"]:raise JournalRetained("The prepared journal account changed")
    value=record["session"];validate_session(value,account)
    if (value["pending"] not in {None,"login-start"} or value["graphical"] is not None
            or value["manager"] is None or value["manager"]["live"] is not None):return False
    if 'bus_view' not in value:offline(account,accounts,sessions)
    elif sessions.owners(account.uid):
        from .user_manager import ManagerPending
        raise ManagerPending('Waiting for the prepared profile login to finish')
    network=restore_network(store,record,require_empty=False)
    if network is None:raise JournalRetained("The prepared session lost its namespace")
    dns=None;manager=None;provider=None;network_service=None;host_bus=None
    try:
        wrapped=JournalNetwork(journal,network)
        dns,provider,network_service=restore_offline_services(journal,wrapped,accounts=accounts)
        if 'host_bus' in record:host_bus=JournalHostBus.restore(journal,dns)
        workers=() if host_bus is None or host_bus.scope.unit.closed else (host_bus.scope.unit,)
        offline(account,accounts,sessions,workers=workers)
        manager=restore_manager(dns.files,value["manager"],provider=provider is not None,catalog="catalog" in value,
                                host_bus='bus_view' in value,network_client=value.get('network_client',False),stock_clients=value.get('stock_clients',False))
        graph=GraphicalSession(manager)
        if graph.info()["LoadState"]!="not-found":
            raise JournalRetained("An unrecorded graphical unit prevents preparation recovery")
        offline(account,accounts,sessions,workers=workers)
        scope=JournalSession(journal,dns,manager,provider=provider,network_service=network_service,host_bus=host_bus)
        scope.close()  # Record close intent before touching the captured policy.
        return True
    finally:
        if provider is not None:provider.release_handles()
        if network_service is not None:network_service.release_handles()
        if host_bus is not None:host_bus.release_handles()
        if manager is not None:
            if manager.pidfd is not None:manager.process.close(manager.pidfd);manager.pidfd=None
            if manager.fd is not None:os.close(manager.fd);manager.fd=None
        if dns is not None:dns.release_handles()
        if network.fd is not None:os.close(network.fd);network.fd=None


class SessionRegistry:
    def __init__(self,journal,store):
        self.journal,self.store=journal,store
        self.profiles={}
        self.deferred=set()
        # Only the in-process supervisor supplies launch inputs. Never
        # reconstruct them from a journal, seat request or user environment.
        self.chain_plans = {}
        self.chain_retry = {}
        self.returned=set()
        self.pending_leave = None
        self.network_watch=None
        self.network_service_watch=None
        from .main_registry import MainRegistry
        self.main = MainRegistry(journal, store)

    def restore(self):
        try:
            self.main.restore()
            for record in self.journal.snapshot()["profiles"]:
                if "session" not in record:continue
                with self.store.locked():
                    try:self.restore_child(record)
                    except (NetworkServicePending,HostBusPending,ManagerPending,WorkerPending):self.deferred.add(record['token'])
            recover_profiles(self.journal,self.store,exclude=set(self.profiles) | self.deferred | self.main.tokens)
            return self
        except BaseException:
            self.release_handles()
            raise

    def restore_child(self, record):
        if 'vpn_chain' in record:
            from .journal_chain_session import retire_child
            retire_child(self.journal, self.store, record)
            return False
        from .journal_session_cleanup import recover_closed_session
        if recover_closed_session(self.journal,self.store,record):return False
        if recover_prepared_session(self.journal,self.store,record):return False
        try:self.profiles[record['token']]=JournalSession.restore(self.journal,self.store,record)
        except (ProcessLookupError,GraphicalRetained):
            if not recover_closed_session(self.journal,self.store,record):raise
            return False
        return True

    def poll_pending_leave(self):
        if self.pending_leave is not None:
            switcher, *transition = self.pending_leave
            self.pending_leave = None
            try:
                switcher.poll_leave(*transition)
            except (RuntimeError, OSError, ValueError):
                # The seat or a captured process can disappear between ticks.
                # Never use the stale request to activate or close another login.
                print("karyo-profile-host: delayed workspace close could not be confirmed", file=sys.stderr)

    def poll(self):
        from .returning import ReturnAfterExit
        from .graphical import GraphicalPending
        from .user_manager import ManagerPending
        self.main.poll()
        self.poll_pending_leave()
        recovered = False
        for token in tuple(self.deferred):
            if time.monotonic() < self.chain_retry.get(token, 0):
                continue
            with self.store.locked():
                record = self.journal.record(token)
                try:
                    live = self.restore_child(record)
                except (NetworkServicePending, HostBusPending, ManagerPending, WorkerPending):
                    # The child is already quarantined. Avoid pinning all
                    # gateways on every host bus tick while its login exits.
                    if 'vpn_chain' in record:
                        self.chain_retry[token] = time.monotonic() + 5
                    continue
                self.chain_retry.pop(token, None)
                self.deferred.remove(token)
                recovered |= not live
        if recovered:
            recover_profiles(self.journal,self.store,exclude=set(self.profiles) | self.deferred | self.main.tokens)
        for token,scope in tuple(self.profiles.items()):
            if not scope.graph.closed and not scope.graph.process.exited(scope.graph.pidfd):continue
            with self.store.locked():
                if token not in self.returned:
                    result=ReturnAfterExit(self.store,scope.dns.files.accounts,scope.graph.sessions).run(scope)
                    print("karyo-profile-host: exited desktop return "+("activated" if result["changed"] else "seat-unchanged"),file=sys.stderr,flush=True)
                    self.returned.add(token)
                try:
                    scope.close()
                    if scope.provider is not None:
                        scope.provider.close();scope.provider.release_handles();scope.provider = None
                    observer = scope.network_service;scope.network_service = None
                    retire_network_service(self.journal, scope.dns, observer)
                except (GraphicalPending,ManagerPending,NetworkServicePending,HostBusPending,WorkerPending):continue
                # Home closure can defer either kind of session past DNS shutdown.
                if scope.chain_forwarder is not None and 'chain_dns' in self.journal.record(scope.token):
                    scope.chain_forwarder.close()
                if 'dns' in self.journal.record(scope.token):
                    scope.dns.close()
                elif not scope.dns.files.closed:
                    raise JournalRetained("The private DNS receipt disappeared before shutdown")
                if self.store.settings(scope.manager.account.name).home_encryption == "fscrypt":
                    from .encrypted_home import EncryptedHomes, HomeBusy
                    try:
                        EncryptedHomes().close(scope.manager.account)
                    except HomeBusy:
                        continue  # Keep the captured journal; do not report closed.
                if scope.forwarding is None and "forwarding" in self.journal.record(scope.token):
                    from .journal_forwarding import JournalForwarding
                    scope.forwarding = JournalForwarding.restore(self.journal, scope.network)
                if scope.forwarding is not None:scope.forwarding.close()
                from .cold_network import ColdNetwork
                if 'cold_network' in self.journal.record(scope.token):
                    ColdNetwork.restore(self.journal, scope.network).close()
                if scope.chain_forwarder is not None and 'vpn_chain' in self.journal.record(scope.token):
                    scope.network.detach()
                scope.network.close()
                scope.release_handles()
                del self.profiles[token];self.returned.discard(token)
        if self.network_watch is not None:
            active = {token:scope for token,scope in dict(self.profiles, **self.main.entries).items()
                      if not scope.closed}
            self.network_watch.poll(active,self.store)
        if self.network_service_watch is not None:
            active = {token:scope for token,scope in dict(self.profiles, **self.main.entries).items()
                      if not scope.closed}
            self.network_service_watch.poll(active,self.store)

    def release_handles(self):
        self.main.release_handles()
        for profile in self.profiles.values():profile.release_handles()
        self.profiles.clear()
        self.deferred.clear()
        self.chain_retry.clear()
        self.returned.clear()
        self.pending_leave = None
