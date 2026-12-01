# SPDX-License-Identifier: GPL-3.0-or-later
"""Explicit real-sudo acceptance in a fresh disposable container; never CTest."""
from pathlib import Path
import hashlib,json,os,pwd,shutil,subprocess,sys,tempfile
SOURCE=Path(__file__).resolve().parents[2]
assert sys.argv[1:2]==['--disposable'] and len(sys.argv)==3
assert os.geteuid()==0 and Path('/.dockerenv').exists(), 'Disposable root container required'
BUILT_MODULE=Path(sys.argv[2]).resolve(strict=True)
sys.path.insert(0,str(SOURCE/'profiles'))
from karyo_profiles.owner_sudo import apply,POLICY,SERVICES
from karyo_profiles.storage import ConfigStore
from karyo_profiles.model import Ownership
from karyo_profiles.context import current
created=[];config=Path('/etc/karyo');original={p:p.read_bytes() for p in (Path('/etc/pam.d/sudo'),Path('/etc/pam.d/sudo-i'))}
module=Path('/usr/lib/x86_64-linux-gnu/security/pam_karyo_owner.so')
assert not config.exists() and not POLICY.exists() and all(not p.exists() for p in SERVICES)
def command(*args,**kw):return subprocess.run(args,capture_output=True,text=True,check=True,**kw)
def password(name,value):command('chpasswd',input=name+':'+value+'\n')
def sudo(name,secret,success):
    result=subprocess.run(['runuser','-u',name,'--','sudo','-k','-S','-p','','--','/usr/bin/id','-u'],input=secret+'\n',capture_output=True,text=True,timeout=12)
    assert (result.returncode==0)==success,(name,result.returncode,result.stderr)
    if success:assert result.stdout.strip()=='0'
    return result
try:
    for name in ('kqa-owner','kqa-work','kqa-independent','kqa-standard'):
        try:pwd.getpwnam(name);raise AssertionError('Existing account')
        except KeyError:pass
        assert not Path('/home',name).exists()
        command('useradd','--create-home','--shell','/bin/bash','--groups','' if name.endswith('standard') else 'sudo','--',name);created.append(name)
    for name,secret in [('kqa-owner','OwnerFixture2026'),('kqa-work','SeparateEntry2026'),('kqa-independent','IndependentFixture2026'),('kqa-standard','StandardFixture2026')]:password(name,secret)
    store=ConfigStore()
    with store.locked():
        store.save_ownership(Ownership((('kqa-owner','kqa-work'),('kqa-independent',),('kqa-standard',))))
        store.save_workspace_name('kqa-work','Lab')
    module.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(BUILT_MODULE,module);module.chmod(0o644)
    apply('enable',str(module));apply('enable',str(module))
    sudo('kqa-work','OwnerFixture2026',True)
    sudo('kqa-work','SeparateEntry2026',False)
    sudo('kqa-independent','IndependentFixture2026',True)
    sudo('kqa-independent','OwnerFixture2026',False)
    sudo('kqa-standard','StandardFixture2026',False)
    password('kqa-owner','ChangedOwnerFixture2026');sudo('kqa-work','ChangedOwnerFixture2026',True)
    # An explicitly empty current mapping takes precedence over a legacy file.
    legacy=Path('/etc/openkaryon');assert not legacy.exists()
    legacy.mkdir(mode=0o755);old=legacy/'desktops.conf';old.write_text('kqa-owner kqa-work\n')
    mapping=config/'desktops.conf';saved=mapping.read_text()
    try:
        mapping.write_text('')
        sudo('kqa-work','SeparateEntry2026',True)
    finally:
        mapping.write_text(saved);old.unlink();legacy.rmdir()
    # Exercise the actual Bash hook, with the read-only UID context helper.
    bindir=Path(tempfile.mkdtemp(prefix='karyo-prompt-',dir='/usr/local/bin'))
    bindir.chmod(0o755)
    helper=bindir/'karyo-workspace-context'
    helper.write_text('#!/usr/bin/python3\nimport sys\nsys.path.insert(0,'+repr(str(SOURCE/'profiles'))+')\nfrom karyo_profiles.context import main\nraise SystemExit(main())\n');helper.chmod(0o755)
    script='source '+str(SOURCE/'apps/terminal/data/bashrc')+'; false; _karyo_workspace_prompt; result=$?; printf "\\nPROMPT_STATUS=%s USER=%s HOME=%s UID=%s\\n" "$result" "$USER" "$HOME" "$UID"'
    result=command('runuser','-u','kqa-work','--','env','PATH='+str(bindir)+':/usr/bin:/bin','bash','--noprofile','--norc','-c',script)
    assert 'kqa-owner[Lab]:' in result.stdout and 'PROMPT_STATUS=1 USER=kqa-work HOME=/home/kqa-work' in result.stdout,result.stdout
    with store.locked():store.save_workspace_name('kqa-work','Renamed')
    result=command('runuser','-u','kqa-work','--','env','PATH='+str(bindir)+':/usr/bin:/bin','bash','--noprofile','--norc','-c',script)
    assert 'kqa-owner[Renamed]:' in result.stdout
    helper.unlink();bindir.rmdir()
    apply('disable',str(module));apply('disable',str(module))
    assert not POLICY.exists() and all(not p.exists() for p in SERVICES)
    assert all(p.read_bytes()==value for p,value in original.items())
    sudo('kqa-work','SeparateEntry2026',True)
    print(json.dumps({'status':'passed','native_sudo_owner_password':True,'separate_entry_password_preserved':True,'independent_user_password':True,'standard_authorization_preserved':True,'changed_owner_password':True,'empty_current_mapping_precedence':True,'original_pam_unchanged':True,'dynamic_prompt_and_real_identity':True}))
finally:
    if POLICY.exists():apply('disable',str(module))
    for name in reversed(created):
        assert pwd.getpwnam(name).pw_dir=='/home/'+name
        command('userdel','--remove','--',name)
    if config.exists():shutil.rmtree(config)
