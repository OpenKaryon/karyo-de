#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cold private DNS services, late native forwarding, and independent cleanup.

For the two disposable networking VMs only. This functional slice does not
remove their SSH carrier or claim a graphical unplugged-cable observation.
"""
from dataclasses import replace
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
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from karyo_profiles.cold_network import ColdNetwork, attach_cold
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.dns import DNSSeed
from karyo_profiles.dns_refresh import PrivateLink
from karyo_profiles.journal import RuntimeJournal
from karyo_profiles.journal_dns import JournalDNS
from karyo_profiles.journal_network import JournalNetwork, offline
from karyo_profiles.journal_network_service import JournalNetworkService
from karyo_profiles.logind import Sessions
from karyo_profiles.networks import NetworkCommand
from karyo_profiles.storage import ConfigStore
from karyo_profiles.underlay import discover_underlay
from native_main_network import Endpoints, client, host_snapshot, require, run
from native_underlay_fixture import UnderlayAddress
from native_network_manager import ordinary_cli
from native_wireguard import WireGuardPeer


def main():
    require(os.getuid()==os.geteuid()==0 and len(sys.argv)==1,'Root fixture without arguments only')
    require(socket.gethostname() in ('karyo-network-debian','karyo-network-ubuntu'), 'Disposable QA VMs only')
    command=NetworkCommand();before=host_snapshot(command)
    tables=command.run('/usr/sbin/nft','-j','list','tables')
    require(before['forwarding'].strip()=='1','Use an already enabled optional runtime')
    physical=discover_underlay(command)
    parent=Path('/var/lib/karyo-qa');parent.mkdir(mode=0o755,exist_ok=True)
    root=Path(tempfile.mkdtemp(prefix='cold-network-',dir=parent))
    print('Fixture state: '+str(root),flush=True)
    accounts,sessions=LocalAccounts(),Sessions()
    store=ConfigStore(root/'config',root/'no-legacy',root/'runtime')
    created=[];contexts=[];addresses=[];endpoints=[];tunnel=None;tunnel_active=False
    result={'kind':'native-cold-network','graphical_or_physical_unplug':False}
    with RuntimeJournal(root/'journal') as journal:
        try:
            for index,label in enumerate(('home','work')):
                used={a.pw_uid for a in pwd.getpwall()}|{a.gr_gid for a in grp.getgrall()}
                uid=next(n for n in range(16000,16100) if n not in used)
                name='karyo-cold-'+str(uid);home=Path('/home')/name
                require(not home.exists(),'Fixture home already exists')
                run('/usr/sbin/useradd','-m','-U','-u',str(uid),'-s','/bin/bash',name)
                account=accounts.by_uid(uid);info=home.stat();created.append((account,(info.st_dev,info.st_ino)))
                run('/usr/sbin/chpasswd',input=name+':'+secrets.token_urlsafe(32)+'\n')
                with store.locked():
                    network=JournalNetwork.prepare_main(journal,store,account,accounts=accounts,sessions=sessions,command=command)
                    scope=SimpleNamespace(journal=journal,network=network,token=network.token,forwarding=None,dns=None)
                    contexts.append(scope)
                    ColdNetwork.start(journal,network)
                    scope.dns=JournalDNS.start(journal,network,DNSSeed(None,()),accounts=accounts,service_view='network-manager')
                    scope.network_service=JournalNetworkService.start(journal,scope.dns,state_root=root/'state')
                    def verify(scope=scope):
                        scope.network.network.verify();scope.dns.services.verify()
                        scope.network_service.verify()
                        if 'cold_network' in journal.record(scope.token):
                            ColdNetwork.restore(journal,scope.network).verify()
                    scope.verify_consumers=verify
                    require(PrivateLink(scope.dns).read('DNS')==[],'Cold resolver acquired an upstream')
                    ColdNetwork.restore(journal,network).verify()
                address=UnderlayAddress('198.19.0.'+str(201+index),network.token);address.create();addresses.append(address)
                endpoint=Endpoints(address.address,label,'198.18.0.'+str(index+1));endpoints.append(endpoint)
            identities=[(s.network.network.identity,s.dns.services.resolver.identity) for s in contexts]
            work_record=journal.record(contexts[1].token)
            with store.locked():
                attach_cold(contexts[0],DNSSeed(physical,(addresses[0].address,)))
            require(journal.record(contexts[1].token)==work_record,'Home attachment changed Work receipt')
            with store.locked():
                require(PrivateLink(contexts[1].dns).read('DNS')==[],'Home attachment changed Work DNS')
            result['home_late_attach']=client(contexts[0].dns,endpoints[0])
            # Exercise the real delete-before-journal-ACK boundary. The next
            # attachment resumes removal from the captured absent table only.
            work=contexts[1];target=DNSSeed(physical,(addresses[1].address,))
            from unittest.mock import patch
            ordinary_close=ColdNetwork.close
            def interrupt(barrier,*,publish=False):
                if not publish:return ordinary_close(barrier,publish=publish)
                value=journal.record(barrier.token)
                journal.change(value,dict(value,cold_network=dict(value['cold_network'],pending='remove')))
                barrier._nft('delete','table','inet','handle',str(value['cold_network']['proof']['handle']))
                raise InterruptedError('Captured removal before journal acknowledgement')
            with store.locked():
                with patch.object(ColdNetwork,'close',interrupt):
                    try:attach_cold(work,target)
                    except InterruptedError:pass
                    else:raise RuntimeError('Missing fixture interruption')
                require(journal.record(work.token)['cold_network']['pending']=='remove','Missing removal intent')
                attach_cold(work,target)
            result['work_interrupted_publication_resumed']=client(work.dns,endpoints[1])
            require(identities==[(s.network.network.identity,s.dns.services.resolver.identity) for s in contexts],
                    'Late attachment replaced a namespace or resolver')
            result['identities_preserved']=True
            home=contexts[0]
            nm=home.network_service.scope
            with store.locked():
                require(nm.nmcli('--get-values','IP4.DNS','device','show','eth0').strip()==addresses[0].address,
                        'Late attachment did not populate the applied NM base DNS')
            tunnel=WireGuardPeer(nm,'home')
            tunnel.start(ordinary_cli);tunnel_active=True
            result['stock_nm_wireguard']=tunnel.probe()
            result['work_during_home_vpn']=client(work.dns,endpoints[1])
            ordinary_cli(nm,'connection','down',tunnel.connection);tunnel_active=False
            requests=endpoints[0].requests
            result['stock_nm_vpn_disconnect_DNS']=client(home.dns,endpoints[0])
            require(endpoints[0].requests>requests,'Post-VPN DNS did not reach the physical seed endpoint')
            # A warm physical DNS change must update NM too, otherwise a later
            # VPN disconnect republishes the previous applied connection data.
            address=UnderlayAddress('198.19.0.203',home.token);address.create();addresses.append(address)
            endpoint=Endpoints(address.address,'home','198.18.0.1');endpoints.append(endpoint)
            from karyo_profiles.network_watch import DNSRefreshMonitor
            messages=[]
            home.graph=SimpleNamespace(closed=False)
            desired=DNSSeed(physical,(address.address,),('qa.test',))
            monitor=DNSRefreshMonitor(read=lambda command:desired,report=messages.append)
            deadline=time.monotonic()+45
            def ready():
                return home.dns.files.plan.seed==desired and monitor.messages.get(home.token) in ('updated','current')
            while not ready() and time.monotonic()<deadline:
                monitor.poll({home.token:home},store)
                if not ready():time.sleep(.5)
            result['warm_refresh_observations']=messages
            require(ready(),'Warm resolver update did not finish: '+str(messages))
            with store.locked():
                require(nm.nmcli('--get-values','IP4.DNS','device','show','eth0').strip()==address.address,
                        'Warm update did not populate applied NM DNS: '+str(messages))
                require(nm.nmcli('--get-values','IP4.SEARCHES','device','show','eth0').strip()=='qa.test',
                        'Warm search-domain update did not reach the applied connection')
            ordinary_cli(nm,'connection','up',tunnel.connection);tunnel_active=True
            tunnel.probe()
            ordinary_cli(nm,'connection','down',tunnel.connection);tunnel_active=False
            requests=endpoint.requests
            result['warm_seed_after_second_vpn_disconnect']=client(home.dns,endpoint)
            require(endpoint.requests>requests,'Warm DNS did not reach the new seed endpoint')
            result['work_after_home_vpn_disconnect']=client(work.dns,endpoints[1])
            tunnel.close();tunnel=None
            home=contexts.pop(0)
            with store.locked():
                home.network_service.close()
                home.dns.close();home.forwarding.close();home.network.close();home.dns.release_handles()
            result['work_after_home_retired']=client(work.dns,endpoints[1])
        finally:
            if tunnel is not None:
                try:
                    if tunnel_active:ordinary_cli(tunnel.scope,'connection','down',tunnel.connection)
                finally:tunnel.close()
            with store.locked():
                for scope in reversed(contexts):
                    if getattr(scope,'network_service',None) is not None:scope.network_service.close()
                    if scope.dns is not None:scope.dns.close()
                    if 'forwarding' in journal.record(scope.token):
                        from karyo_profiles.journal_forwarding import JournalForwarding
                        lease=scope.forwarding or JournalForwarding.restore(journal,scope.network)
                        lease.close()
                    if 'cold_network' in journal.record(scope.token):ColdNetwork.restore(journal,scope.network).close()
                    scope.network.close()
                    if scope.dns is not None:scope.dns.release_handles()
            for endpoint in reversed(endpoints):endpoint.close()
            for address in reversed(addresses):address.close()
            require(not journal.snapshot()['profiles'],'Retain accounts while receipts remain')
            for account,identity in reversed(created):
                offline(account,accounts,sessions);home=Path(account.home);info=home.stat()
                require((info.st_dev,info.st_ino)==identity,'Fixture home changed; retain account')
                run('/usr/sbin/userdel','-r',account.name)
    require(host_snapshot(command)==before,'Host routes or resolver changed')
    require(command.run('/usr/sbin/nft','-j','list','tables')==tables,'Host firewall inventory changed')
    result['cleanup_and_host_baseline']=True
    (root/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
