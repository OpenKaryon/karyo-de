# SPDX-License-Identifier: GPL-3.0-or-later
"""Persisted window desktops generate only this session's compositor config."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

SOURCE=Path(__file__).resolve().parents[1]


class DesktopSessionTest(unittest.TestCase):
    def test_saved_names_and_shortcuts_survive_a_new_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); runtime=root/'run';runtime.mkdir(mode=0o700)
            config=root/'config/karyo';config.mkdir(parents=True)
            names=['Build & review','Terminal','Notes']
            original=json.dumps(names);(config/'desktops.json').write_text(original)
            helper=root/'prepare'
            helper.write_text((SOURCE/'session/desktops.in').read_text().replace('@CMAKE_INSTALL_FULL_DATADIR@', str(SOURCE)))
            helper.chmod(0o755)
            # The packaged source lives at share/karyo/session; provide that view.
            data=root/'share/karyo';data.mkdir(parents=True);(data/'session').symlink_to(SOURCE/'session')
            helper.write_text((SOURCE/'session/desktops.in').read_text().replace('@CMAKE_INSTALL_FULL_DATADIR@',str(root/'share')))
            env=dict(os.environ,XDG_RUNTIME_DIR=str(runtime),XDG_CONFIG_HOME=str(root/'config'))
            for attempt in range(2):
                result=subprocess.run([str(helper)],env=env,capture_output=True,text=True,check=True)
                path=Path(result.stdout.strip());self.assertEqual(path.parent,runtime)
                parsed=ET.parse(path/'rc.xml')
                self.assertEqual([item.text for item in parsed.findall('desktops/names/name')],names)
                bindings={item.attrib['key']:item.find('action').attrib for item in parsed.findall('keyboard/keybind')}
                self.assertEqual(bindings['W-Tab']['name'],'GoToDesktop')
                self.assertEqual(bindings['C-A-Right']['command'],'karyo-workspace-cycle next')
            self.assertEqual((config/'desktops.json').read_text(),original)

    def test_preferences_unavailable_before_unlock_are_loaded_afterwards(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);runtime=root/'run';runtime.mkdir(mode=0o700)
            data=root/'share/karyo';data.mkdir(parents=True);(data/'session').symlink_to(SOURCE/'session')
            config=root/'config/karyo';config.mkdir(parents=True)
            helper=root/'prepare';helper.write_text((SOURCE/'session/desktops.in').read_text().replace('@CMAKE_INSTALL_FULL_DATADIR@',str(root/'share')));helper.chmod(0o755)
            env=dict(os.environ,XDG_RUNTIME_DIR=str(runtime),XDG_CONFIG_HOME=str(root/'config'))
            result=subprocess.run([str(helper)],env=env,capture_output=True,text=True,check=True)
            generated=Path(result.stdout.strip())
            names=['Research','Build']
            (config/'desktops.json').write_text(json.dumps(names))
            compositor=subprocess.Popen([sys.executable,'-c',
                "import signal,time; signal.signal(signal.SIGHUP,lambda *a:None); print('ready',flush=True); time.sleep(60)"],stdout=subprocess.PIPE,text=True)
            try:
                self.assertEqual(compositor.stdout.readline().strip(),'ready')
                subprocess.run([str(helper),'--reload'],env=dict(env,KARYO_LABWC_CONFIG=str(generated),LABWC_PID=str(compositor.pid)),capture_output=True,text=True,check=True)
                self.assertEqual([x.text for x in ET.parse(generated/'rc.xml').findall('desktops/names/name')],names)
            finally:
                compositor.terminate();compositor.wait(timeout=5);compositor.stdout.close()

    def test_broken_preferences_do_not_block_login_or_delete_the_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);root.chmod(0o700)
            data=root/'share/karyo';data.mkdir(parents=True);(data/'session').symlink_to(SOURCE/'session')
            config=root/'config/karyo';config.mkdir(parents=True);broken=config/'desktops.json';broken.write_text('broken preferences')
            helper=root/'prepare';helper.write_text((SOURCE/'session/desktops.in').read_text().replace('@CMAKE_INSTALL_FULL_DATADIR@',str(root/'share')));helper.chmod(0o755)
            result=subprocess.run([str(helper)],env=dict(os.environ,XDG_RUNTIME_DIR=str(root),XDG_CONFIG_HOME=str(root/'config')),capture_output=True,text=True,check=True)
            self.assertEqual(ET.parse(Path(result.stdout.strip())/'rc.xml').findtext('desktops/names/name'),'Desktop 1')
            self.assertEqual(broken.read_text(),'broken preferences')


if __name__ == '__main__':unittest.main()
