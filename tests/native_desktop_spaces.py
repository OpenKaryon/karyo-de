# SPDX-License-Identifier: GPL-3.0-or-later
"""Actual stock-compositor create/switch/window visibility and restart checks."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import time

source=Path(__file__).resolve().parents[1]
binary=Path(sys.argv[1]).resolve();base=Path(sys.argv[2]).resolve();base.mkdir(parents=True,exist_ok=True)
run=Path(tempfile.mkdtemp(prefix='run-',dir=base))
runtime=run/'runtime';runtime.mkdir(mode=0o700)
config=run/'config';config.mkdir()
data=run/'share/karyo';data.mkdir(parents=True);(data/'session').symlink_to(source/'session')
helper=run/'prepare';helper.write_text((source/'session/desktops.in').read_text().replace('@CMAKE_INSTALL_FULL_DATADIR@',str(run/'share')));helper.chmod(0o755)
env=dict(os.environ,XDG_RUNTIME_DIR=str(runtime),XDG_CONFIG_HOME=str(config),HOME=str(run),
    WLR_BACKENDS='headless',WLR_RENDERER='pixman',WLR_LIBINPUT_NO_DEVICES='1',
    WAYLAND_DISPLAY='wayland-0',QT_QPA_PLATFORM='wayland',QT_STYLE_OVERRIDE='Fusion')
records=[]
for reopen in (False,True):
    configuration=subprocess.check_output([str(helper)],env=env,text=True).strip()
    # This fixture tests stock compositor groups, independently of login authentication.
    # Replace only the generated symlink, never the installed session autostart.
    startup=Path(configuration)/'autostart';assert startup.is_symlink();startup.unlink()
    startup.write_text('#!/bin/sh\nexit 0\n');startup.chmod(0o700)
    log=run/('compositor-reopen.log' if reopen else 'compositor-create.log')
    with log.open('wb') as stream:
        compositor=os.environ.get('KARYO_TEST_COMPOSITOR', 'labwc')
        process=subprocess.Popen([compositor,'-C',configuration,'-s','/bin/true'],env=env,stdout=stream,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+10
            while not (runtime/env['WAYLAND_DISPLAY']).exists():
                if process.poll() is not None or time.monotonic()>deadline:raise RuntimeError('Native compositor did not start: '+str(log))
                time.sleep(.05)
            env['LABWC_PID']=str(process.pid);env['KARYO_LABWC_CONFIG']=configuration
            args=[str(binary),str(run),str(helper)] + (['--reopen'] if reopen else [])
            result=subprocess.run(args,env=env,capture_output=True,text=True,timeout=22)
            (run/('probe-reopen.log' if reopen else 'probe-create.log')).write_text(result.stdout+result.stderr)
            if result.returncode:raise RuntimeError('Native desktop probe failed '+str(result.returncode)+': '+str(run))
            values=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
            assert len(values)==1 and values[0]['status']=='passed';records.append(values[0])
            saved=json.loads((config/'karyo/desktops.json').read_text());assert len(saved)==2 and saved[1]=='Native second'
        finally:
            process.terminate()
            try:process.wait(timeout=8)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=3)
result={'status':'passed','observations':records,'evidence':str(run)}
(run/'result.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result))
