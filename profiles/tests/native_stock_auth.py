# SPDX-License-Identifier: GPL-3.0-or-later
"""Ordinary no-login client exercise through real interactive stock polkit."""
import fcntl
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import termios
import time


def run(password_file):
    password = Path(password_file).read_bytes().strip() + b'\n'
    code = """import json,os,select,subprocess,sys
sys.path.insert(0,SOURCE)
from karyo_profiles.tailscale_client import command,HELPER
reader,writer=os.pipe()
agent=subprocess.Popen(['/usr/bin/pkttyagent','--process',str(os.getpid()),'--notify-fd',str(writer)],pass_fds=(writer,))
os.close(writer)
try:
 assert select.select([reader],[],[],5)[0] and os.read(reader,1)==b'','The ordinary auth agent did not register'
 os.close(reader)
 subprocess.run(['/usr/bin/pkexec','--disable-internal-agent',HELPER],check=True,timeout=40)
 for args in (['set','--hostname=karyo-stock-entry-qa'],['status','--json']):
  result=subprocess.run(command(args,os.environ),capture_output=True,text=True,timeout=10)
  assert result.returncode==0,'The private stock CLI operation failed'
  if args[0]=='status':assert json.loads(result.stdout)['BackendState']=='NeedsLogin'
 print('STOCK_CLIENT_ENTRY_PASS',flush=True)
finally:
 agent.terminate();agent.wait(timeout=3)
""".replace('SOURCE', repr(str(Path(__file__).resolve().parents[1])))
    master, slave = pty.openpty()
    def terminal():
        os.setsid();fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    child = subprocess.Popen(['/usr/bin/python3','-I','-c',code],stdin=slave,stdout=slave,stderr=slave,
                             preexec_fn=terminal,close_fds=True,env=dict(os.environ,LANG='C.UTF-8'))
    os.close(slave)
    output, answered = bytearray(), False
    try:
        deadline = time.monotonic() + 55
        while time.monotonic() < deadline:
            if select.select([master],[],[],.1)[0]:
                try:block=os.read(master,4096)
                except OSError:break
                if not block:break
                output.extend(block)
            # Text agents may print before disabling echo/flushing input. Wait
            # for their actual hidden-input state so the fixture never sends
            # its generated password into the echoed or flushed interval.
            if b'Password:' in output and not answered and not termios.tcgetattr(master)[3] & termios.ECHO:
                os.write(master,password);answered=True
            if child.poll() is not None:break
        if child.poll() is None:child.kill()
        status = child.wait(timeout=3)
        # Authentication text may contain native account details: don't print it.
        if status != 0 or not answered or b'STOCK_CLIENT_ENTRY_PASS' not in output:
            raise RuntimeError('The ordinary polkit/stock CLI fixture failed (status=' + str(status) + ', password_prompt=' + str(answered) + '): ' + bytes(output).replace(password.strip(),b'[REDACTED]').decode(errors='replace')[-2400:])
        return {'real_polkit_self_authentication':True,'ordinary_stock_cli_entry':True}
    finally:os.close(master)
