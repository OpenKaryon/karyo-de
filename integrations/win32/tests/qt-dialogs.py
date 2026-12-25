#!/usr/bin/python3 -I
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise real native Qt dialogs without launching Wine or creating a prefix.

The unmodified launcher and dialog helper run as they do for a user. The test-only
library from dialog-probe.cpp is preloaded, operates the widgets inside the helper
and reports them. --installed uses the package and the library of the QA image;
otherwise both build products are given and the entrypoint is staged privately.
"""
import argparse,json,os,pwd,subprocess,sys,tempfile
from pathlib import Path

SOURCE=Path(__file__).resolve().parents[1]
FILTER='Приложения и установщики Windows (*.exe *.EXE *.msi *.MSI)'
INSTALLED_HELPER=Path('/usr/libexec/karyo/karyo-win32-dialog')
INSTALLED_PROBE=Path('/usr/share/karyo-qa/karyo-win32-dialog-probe.so')


def require(value,message):
    if not value:raise RuntimeError(message)


def staged_launcher(work,helper):
    """Render the real entrypoint for a private installation directory."""
    libexec=work/'libexec';(libexec/'karyo/win32').mkdir(parents=True)
    (libexec/'karyo/win32/karyo_win32').symlink_to(SOURCE/'karyo_win32')
    (libexec/'karyo/karyo-win32-dialog').symlink_to(helper)
    text=(SOURCE/'entrypoint.in').read_text(encoding='utf-8').replace('@CMAKE_INSTALL_FULL_LIBEXECDIR@',str(libexec))
    entry=work/'karyo-win32';entry.write_text(text,encoding='utf-8')
    return [sys.executable,'-I',str(entry)]


class Session:
    def __init__(self,work,probe):
        self.report=work/'report.jsonl'
        # A preload list is separated by spaces and colons; the private link has neither.
        library=work/'probe.so';library.symlink_to(probe)
        self.environment={**os.environ,'HOME':'/not-the-real-home','XDG_CONFIG_HOME':str(work/'config'),
            'LANG':'C.UTF-8','LC_ALL':'C.UTF-8','LD_PRELOAD':str(library),'KARYO_DIALOG_PROBE_REPORT':str(self.report)}
        self.environment.setdefault('QT_QPA_PLATFORM','offscreen')

    def run(self,command,action='',name='',data=b''):
        self.report.unlink(missing_ok=True)
        environment={**self.environment,'KARYO_DIALOG_PROBE_ACTION':action,'KARYO_DIALOG_PROBE_NAME':name}
        result=subprocess.run(command,env=environment,input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
        lines=self.report.read_text(encoding='utf-8').split('\n') if self.report.exists() else []
        windows=[json.loads(line) for line in lines if line]
        details=ascii((result.returncode,result.stderr.decode('utf-8','replace'),windows))
        require(not any('failure' in window for window in windows),'Dialog probe failed: '+details)
        for window in windows:
            require(window['application']=='Приложения Windows — Karyo','Wrong application name')
            require(window['desktop']=='karyo-win32','Qt window has no installed desktop identity')
            require(window['icon'],'Qt window has no fallback icon')
        return result,windows,details


def unprivileged(window):
    fields=dict(line.split(':',1) for line in window['status'].splitlines() if ':' in line)
    return (all(int(value)==os.getuid() for value in fields['Uid'].split()) and fields['NoNewPrivs'].strip()=='1'
        and all(int(fields[key],16)==0 for key in ('CapEff','CapPrm','CapInh','CapAmb')))


def check_picker(window,directory):
    require(window['class']=='QFileDialog','Expected a real visible QFileDialog')
    require(window['title']=='Запустить приложение Windows','Wrong picker title')
    require(window['filters']==[FILTER] and window['existing_file'],'Wrong picker filter or mode')
    require(window['directory']==str(directory),'Picker opened another directory')


def check_error(window,text):
    require(window['class']=='QMessageBox','Expected a real visible QMessageBox')
    require(window['title']=='Не удалось запустить приложение Windows' and window['critical'],'Wrong error window')
    require(window['plain'],'Error message can be read as markup')
    require(window['text']==text,'Error window shows another message')


def main():
    parser=argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--installed',action='store_true')
    parser.add_argument('--helper',type=Path,help='Built karyo-win32-dialog, without --installed.')
    parser.add_argument('--probe',type=Path,help='Built dialog probe library; default with --installed: '+str(INSTALLED_PROBE))
    args=parser.parse_args()
    if args.installed and args.helper:parser.error('--installed always uses the installed helper')
    if not args.installed and not (args.helper and args.probe):parser.error('--helper and --probe are required without --installed')
    if os.getuid()==0:
        if args.installed:raise RuntimeError('Use an ordinary QA account')
        print('Skipped: the dialogs need an ordinary user');return 77
    helper=INSTALLED_HELPER if args.installed else args.helper.resolve(strict=True)
    probe=(args.probe or INSTALLED_PROBE).resolve()
    require(helper.is_file(),'Missing dialog helper: '+str(helper))
    require(probe.is_file(),'Missing dialog probe, see tests/installed.Dockerfile: '+str(probe))
    home=Path(pwd.getpwuid(os.getuid()).pw_dir).resolve(strict=True)
    storage=home/'.local/share/karyo/windows';existing=storage.exists()
    require(not (args.installed and existing),'GUI-only QA requires no existing Windows storage')

    with tempfile.TemporaryDirectory(prefix='karyo-win32-dialogs-') as temporary:
        work=Path(temporary).resolve();session=Session(work,probe);cases=[]
        launcher=['/usr/bin/karyo-win32'] if args.installed else staged_launcher(work,helper)

        result,windows,details=session.run(launcher,'cancel')
        require(result.returncode==0 and result.stdout==b'' and len(windows)==1,'Cancel must succeed silently: '+details)
        check_picker(windows[0],home);require(unprivileged(windows[0]),'Picker kept privileges')
        seen=[windows[0]['class']];cases.append('cancelled picker')

        result,windows,details=session.run([*launcher,'--gui',str(home/'not-a-windows-program.exe')])
        require(result.returncode==1 and result.stdout==b'' and len(windows)==1,'Invalid file must fail: '+details)
        require('not-a-windows-program' in windows[0]['text'],'Error message lost file context')
        check_error(windows[0],windows[0]['text']);require(unprivileged(windows[0]),'Error window kept privileges')
        require('karyo-win32: '+windows[0]['text'] in result.stderr.decode('utf-8'),'Terminal message differs')
        seen.append(windows[0]['class']);cases.append('error of a missing file')

        # The launcher opens the chosen file and rejects its contents, not its name.
        folder=work/'Папка\nпрограмм';folder.mkdir();program=folder/'Пример $(touch nope)\nфайл.exe'
        program.write_bytes(b'not a PE file')
        result,windows,details=session.run(launcher,'choose',str(program))
        require(result.returncode==1 and len(windows)==2,'Invalid choice must fail: '+details)
        check_picker(windows[0],home)
        check_error(windows[1],'Поддерживаются Windows PE-приложения EXE и установщики MSI.')
        cases.append('launcher reads the chosen path')

        result,windows,details=session.run([str(helper),'choose',str(folder)],'choose',program.name)
        require(result.returncode==0 and result.stdout==os.fsencode(program)+b'\0','Chosen path changed: '+details)
        check_picker(windows[0],folder);cases.append('exact path with newlines')

        result,windows,details=session.run([str(helper),'choose',str(folder)],'cancel')
        require(result.returncode==0 and result.stdout==b'','Cancelled helper returned a path: '+details)
        cases.append('cancelled helper')

        message='<b>Файл</b> & <i>x</i>.exe\nЖурнал: /tmp/Пример\nконец'
        result,windows,details=session.run([str(helper),'error'],data=message.encode('utf-8'))
        require(result.returncode==0 and result.stdout==b'' and len(windows)==1,'Error window failed: '+details)
        check_error(windows[0],message);cases.append('markup stays plain text')

        for arguments,data in ((['error'],b''),(['error'],b'a'*65537),(['error'],b'\xff'),(['error'],b'\xd0'),
                               (['error','extra'],b'text'),(['choose'],b''),(['unknown'],b''),([],b'')):
            result,windows,details=session.run([str(helper),*arguments],data=data)
            require(result.returncode==2 and result.stdout==b'' and not windows,'Bad request was accepted: '+details)
        cases.append('refused requests open no window')
        require(storage.exists()==existing,'GUI-only path created a prefix')

    print(json.dumps({'accepted':True,'uid':os.getuid(),'installed':args.installed,'dialogs':seen,
        'desktop_identity':'karyo-win32','no_prefix':True,'cases':cases}))
    return 0


if __name__=='__main__':raise SystemExit(main())
