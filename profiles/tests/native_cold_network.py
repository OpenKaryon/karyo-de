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
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from karyo_profiles.cold_network import ColdNetwork, attach_cold
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.dns import DNSSeed
from karyo_profiles.dns_refresh import PrivateLink
from karyo_profiles.journal import RuntimeJournal
from karyo_profiles.journal_dns import JournalDNS
from karyo_profiles.journal_network import JournalNetwork, offline
from karyo_profiles.logind import Sessions
from karyo_profiles.networks import NetworkCommand
from karyo_profiles.storage import ConfigStore
from karyo_profiles.underlay import discover_underlay
from native_main_network import Endpoints, client, host_snapshot, require, run
from native_underlay_fixture import UnderlayAddress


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
    created=[];contexts=[];addresses=[];endpoints=[]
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
                    scope.dns=JournalDNS.start(journal,network,DNSSeed(None,()),accounts=accounts)
                    def verify(scope=scope):
                        scope.network.network.verify();scope.dns.services.verify()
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
            home=contexts.pop(0)
            with store.locked():
                home.dns.close();home.forwarding.close();home.network.close();home.dns.release_handles()
            result['work_after_home_retired']=client(work.dns,endpoints[1])
        finally:
            with store.locked():
                for scope in reversed(contexts):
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
