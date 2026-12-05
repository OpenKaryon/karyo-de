#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Native isolation, restart and cleanup of unchanged declared Unix services."""
import grp,json,os,pwd,secrets,socket,sys,tempfile
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from karyo_profiles.credentials import LocalAccounts
from karyo_profiles.dns import discover_dns
from karyo_profiles.journal import RuntimeJournal
from karyo_profiles.journal_dns import JournalDNS
from karyo_profiles.journal_network import JournalNetwork,offline
from karyo_profiles.journal_network_service import JournalNetworkService
from karyo_profiles.logind import Sessions
from karyo_profiles.networks import NetworkCommand
from karyo_profiles.service_declaration import load
from karyo_profiles.storage import ConfigStore
from karyo_profiles.underlay import discover_underlay
from native_main_network import Endpoints,client,host_snapshot,require,run
from native_network_service_recovery import restore_context
require(os.geteuid()==0 and socket.gethostname() in ('karyo-native-builder', 'karyo-network-debian', 'karyo-network-ubuntu'),'Use the dedicated current QA clone')
base=Path('/var/lib/karyo-qa');base.mkdir(mode=0o700,exist_ok=True)
root=Path(tempfile.mkdtemp(prefix='registered-service-',dir=base))
script=Path('/usr/local/libexec/karyo-qa/registered-echo.py');script.parent.mkdir(parents=True,exist_ok=True)
script.write_text("""import argparse,json,os,pathlib,socket
p=argparse.ArgumentParser();p.add_argument('--socket');p.add_argument('--state');a=p.parse_args()
state=pathlib.Path(a.state);n=int(state.read_text())+1 if state.exists() else 1;state.write_text(str(n))
s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);s.bind(a.socket);os.chmod(a.socket,0o600);s.listen(16)
while True:
 c,_=s.accept()
 with c:
  value=c.recv(128)
  if value:c.sendall(json.dumps({'reply':value.decode(),'starts':n,'namespace':os.readlink('/proc/self/ns/net')}).encode())
""");script.chmod(0o755)
decl=Path('/usr/share/karyo/workspace-services/org.example.QAService.json');decl.parent.mkdir(parents=True,exist_ok=True)
decl.write_text(json.dumps({'schema':1,'id':'org.example.QAService','executable':'/usr/bin/python3','arguments':[str(script),'--socket={socket}','--state={state}/starts'],'socket':'daemon.sock','workstation_only':False})+'\n');decl.chmod(0o644)
definition=load('org.example.QAService')
command,accounts,sessions=NetworkCommand(),LocalAccounts(),Sessions();baseline=host_snapshot(command)
seed=discover_dns(discover_underlay(command),command);store=ConfigStore(root/'config',root/'absent',root/'runtime')
contexts=[];created=[];report={'fixture':'native unchanged Unix service; no external VPN admission','real_credentials':False}
with RuntimeJournal(root/'journal') as journal:
 try:
  for label in ('home','work'):
   used={v.pw_uid for v in pwd.getpwall()}|{v.gr_gid for v in grp.getgrall()};uid=next(v for v in range(16200,16300) if v not in used);name='karyo-reg-'+str(uid)
   run('/usr/sbin/useradd','-m','-U','-u',str(uid),'-s','/bin/bash',name);account=accounts.by_uid(uid);created.append(account)
   run('/usr/sbin/chpasswd',input=name+':'+secrets.token_urlsafe(24)+'\n')
   with store.locked():
    network=JournalNetwork.prepare_main(journal,store,account,accounts=accounts,sessions=sessions,command=command)
    value={'network':network,'dns':None,'service':None,'endpoint':None};contexts.append(value)
    before=journal.record(network.token);journal.change(before,dict(before,network=dict(before['network'],contents='tunnel')));network.network.contents='tunnel'
    command.run('/usr/bin/udevadm','settle','--timeout=5');network.network.verify()
    dns=JournalDNS.start(journal,network,seed,accounts=accounts,service_view='network-manager');value['dns']=dns
    endpoint=Endpoints(network.network.spec.host,label,'198.18.0.'+str(len(contexts)));value['endpoint']=endpoint
    service=JournalNetworkService.start(journal,dns,state_root=root/'state');value['service']=service
    command.run('/usr/bin/busctl','--address='+dns.files.plan.bus_address,'--timeout=3s','call','org.freedesktop.resolve1','/org/freedesktop/resolve1','org.freedesktop.resolve1.Manager','SetLinkDNS','ia(iay)',str(network.network.indices[1]),'1','2','4',*network.network.spec.host.split('.'))
    report[label+'_before']=client(dns,endpoint)
    stock=service.ensure_stock(definition);value['stock']=stock
    require(journal.snapshot()['schema']==23,'The registered service receipt did not select schema23')
    require(stock.scope.unit.identity.pid in service.stock_pids(),'Stock service is missing from owned consumers')
    report[label+'_after']=client(dns,endpoint)
    restored_network,restored_dns,restored_service=restore_context(journal,store,root,journal.record(network.token),accounts)
    try:
     restored=restored_service.ensure_stock(definition);require(restored.scope.unit.identity==stock.scope.unit.identity,'Fresh restore replaced the native service')
    finally:
     restored_service.release_handles();restored_dns.release_handles();os.close(restored_network.network.fd);restored_network.network.fd=None
  require(len({x['network'].network.identity for x in contexts})==2,'Workspace network stacks overlap')
  require(len({x['stock'].scope.socket_identity for x in contexts})==2,'Workspace sockets overlap')
  first,neighbor=contexts;neighbor_lifetime=neighbor['stock'].scope.unit.identity
  with store.locked():
   first['stock'].close();neighbor['stock'].verify();report['work_while_home_stopped']=client(neighbor['dns'],neighbor['endpoint'])
   first['stock']=first['service'].ensure_stock(definition)
   require(neighbor['stock'].scope.unit.identity==neighbor_lifetime,'Home restart changed Work service')
   report['home_restarted']=client(first['dns'],first['endpoint']);report['work_after_restart']=client(neighbor['dns'],neighbor['endpoint'])
   report['persistent_private_state']=int((first['stock'].scope.data/'starts').read_text())==2
 finally:
  with store.locked():
   for value in reversed(contexts):
    if value['service'] is not None:value['service'].close()
   for value in reversed(contexts):
    if value['endpoint'] is not None:value['endpoint'].close()
    if value['dns'] is not None:value['dns'].close()
    value['network'].close()
  require(not journal.snapshot()['profiles'],'Native fixture retained resources; retain accounts')
  for account in reversed(created):offline(account,accounts,sessions);run('/usr/sbin/userdel','-r',account.name)
require(host_snapshot(command)==baseline,'Host network or DNS changed')
report.update(independent_network_dns_sockets=True,normal_restart=True,captured_restore=True,owned_cleanup=True,host_preserved=True)
(root/'result.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps({'status':'passed','receipt':str(root/'result.json'),**report}))
