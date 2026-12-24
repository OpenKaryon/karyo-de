# SPDX-License-Identifier: GPL-3.0-or-later
"""Check the launcher using isolated command fixtures, without starting a desktop."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

SOURCE = Path(__file__).resolve().parents[1]


class SessionLauncherTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        data = self.root / "share/karyo/session"
        shutil.copytree(SOURCE / "session/labwc", data / "labwc")
        (data / "labwc/autostart").chmod(0o755)
        for helper in ("keyboard", "renderer"):
            shutil.copyfile(SOURCE / "session" / helper, data / helper)
        source = (SOURCE / "session/karyo-session.in").read_text()
        launcher = source.replace("@CMAKE_INSTALL_FULL_DATADIR@", str(self.root / "share"))
        launcher = launcher.replace("@CMAKE_INSTALL_FULL_LIBEXECDIR@", str(self.root / "libexec"))
        desktop_helper = self.root / "libexec/karyo/session-desktops"
        desktop_helper.parent.mkdir(parents=True)
        desktop_helper.write_text((SOURCE / "session/desktops.in").read_text().replace("@CMAKE_INSTALL_FULL_DATADIR@", str(self.root / "share")))
        desktop_helper.chmod(0o755)
        self.launcher = self.bin / "karyo-session"
        self.launcher.write_text(launcher)
        self.launcher.chmod(0o755)
        for name in ("karyo-shell", "karyo-lock"):
            self.program(name, "#!/bin/sh\nexit 0\n")
        self.program("labwc", """#!/bin/sh
printf '%s\n' "$XDG_CURRENT_DESKTOP" "$XDG_SESSION_TYPE" "$QT_STYLE_OVERRIDE" "$@" > "$PROBE"
exit 7
""")
        self.program("mkdir", '#!/bin/sh\nexec /bin/mkdir "$@"\n')
        self.env = dict(os.environ, PATH=str(self.bin),
                        HOME=str(self.root), XDG_RUNTIME_DIR=str(self.root),
                        XDG_STATE_HOME=str(self.root / "state"), PROBE=str(self.root / "probe"),
                        DBUS_SESSION_BUS_ADDRESS="unix:path=/fixture")
        self.env["XDG_CURRENT_DESKTOP"] = "ExistingDesktop"
        self.env["WLR_RENDERER"] = "pixman"

    def program(self, name, text):
        path = self.bin / name
        path.write_text(text)
        path.chmod(0o755)

    def run_launcher(self, *args):
        return subprocess.run([str(self.launcher), *args], env=self.env,
                              capture_output=True, text=True)

    def test_public_screenshot_shortcut_modes(self):
        root = ET.parse(SOURCE / "session/labwc/rc.xml").getroot()
        bindings = {item.attrib["key"]: item.find("action").attrib.get("command")
                    for item in root.findall("keyboard/keybind")}
        expected = {"C-S-1": "--region", "C-S-2": "--region --edit",
                    "C-S-3": "--screen --edit", "C-S-4": "--window --edit",
                    "Print": "--region --edit", "W-S-s": "--region", "C-Print": "--screen"}
        for key, mode in expected.items():
            self.assertEqual(bindings[key], "karyo-snip " + mode)

    def test_preflight_and_missing_backend(self):
        self.assertEqual(self.run_launcher("--check").returncode, 0)
        (self.bin / "karyo-shell").unlink()
        result = self.run_launcher("--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("karyo-shell", result.stderr)

    def test_scoped_environment_and_compositor_status(self):
        result = self.run_launcher()
        self.assertEqual(result.returncode, 7)
        lines = (self.root / "probe").read_text().splitlines()
        self.assertEqual(lines[:4], ["Karyo", "wayland", "Karyo", "-C"])
        generated = Path(lines[4])
        self.assertEqual(generated.parent, self.root)
        self.assertTrue(generated.name.startswith('karyo-labwc-'))
        self.assertEqual(ET.parse(generated / 'rc.xml').findtext('desktops/names/name'), 'Desktop 1')
        self.assertEqual((generated / 'autostart').resolve(), self.root / 'share/karyo/session/labwc/autostart')
        self.assertEqual(self.env["XDG_CURRENT_DESKTOP"], "ExistingDesktop")

    def test_terminal_preference_is_scoped_and_respects_explicit_choice(self):
        self.program("karyo-terminal", "#!/bin/sh\nexit 0\n")
        self.program("labwc", '#!/bin/sh\nprintf "%s" "$TERMINAL" > "$PROBE"\n')
        self.env.pop("TERMINAL", None)
        self.assertEqual(self.run_launcher().returncode, 0)
        self.assertEqual((self.root / "probe").read_text(), "karyo-terminal")
        self.env["TERMINAL"] = "existing-terminal"
        self.assertEqual(self.run_launcher().returncode, 0)
        self.assertEqual((self.root / "probe").read_text(), "existing-terminal")

    def test_managed_network_context_selects_scoped_commands_and_catalog(self):
        endpoint='/run/karyo-network-manager-'+ 'ab'*16 +'/client.json'
        self.program('karyo-network-context','#!/bin/sh\nprintf "%s\\n" "'+endpoint+'"\n')
        scoped=self.root/'libexec/karyo/network-clients';scoped.mkdir(parents=True)
        (scoped/'nmcli').write_text('#!/bin/sh\nexit 0\n');(scoped/'nmcli').chmod(0o755)
        self.program('nmcli','#!/bin/sh\nexit 0\n')
        self.program('labwc','#!/bin/sh\nprintf "%s\\n" "$KARYO_NETWORK_ENDPOINT" "$DBUS_SYSTEM_BUS_ADDRESS" "$XDG_DATA_DIRS" > "$PROBE"\ncommand -v nmcli >> "$PROBE"\n')
        self.env['DBUS_SYSTEM_BUS_ADDRESS']='unix:path=/existing-host-bus'
        self.assertEqual(self.run_launcher().returncode,0)
        lines=(self.root/'probe').read_text().splitlines()
        self.assertEqual(lines[:2],[endpoint,'unix:path=/existing-host-bus'])
        self.assertIn(str(self.root/'share/karyo/profile-catalog/network'),lines[2].split(':'))
        self.assertEqual(lines[3],str(scoped/'nmcli'))

    def test_preflight_requires_configuration_helpers(self):
        (self.root / "share/karyo/session/keyboard").unlink()
        result = self.run_launcher("--check")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("configuration is unavailable", result.stderr)

    def test_user_profile_overrides_system_and_legacy_settings(self):
        self.program("labwc", '#!/bin/sh\nprintf "%s\\n" "$XKB_DEFAULT_LAYOUT" "$WLR_RENDERER" > "$PROBE"\n')
        for directory, layout in (("openkaryon", "us"), ("karyo", "ru,us")):
            profile = self.root / ".config" / directory / "session.env"
            profile.parent.mkdir(parents=True)
            profile.write_text(f"XKB_DEFAULT_LAYOUT={layout}\nWLR_RENDERER=gles2\n")
        result = self.run_launcher()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "probe").read_text().splitlines(), ["ru,us", "gles2"])

    def test_shell_restart_limit(self):
        self.env["SHELL_PROBE"] = str(self.root / "shell-runs")
        self.env["AUTOSTART_PROBE"] = str(self.root / "autostart-runs")
        self.env["FILES_PROBE"] = str(self.root / "files-runs")
        self.program("karyo-files", '#!/bin/sh\nprintf "%s\\n" "$*" >> "$FILES_PROBE"\n')
        self.program("dex", '#!/bin/sh\nprintf "%s\\n" "$*" >> "$AUTOSTART_PROBE"\n')
        self.program("karyo-shell", '#!/bin/sh\nprintf "run\\n" >> "$SHELL_PROBE"\nexit 1\n')
        self.program("sleep", "#!/bin/sh\nexit 0\n")
        self.program("date", "#!/bin/sh\necho 100\n")
        self.program("dbus-update-activation-environment", "#!/bin/sh\nexit 0\n")
        autostart = self.root / "share/karyo/session/labwc/autostart"
        result = subprocess.run([str(autostart)], env=self.env,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertEqual((self.root / "files-runs").read_text().splitlines(), ["--dbus-service"])
        self.assertEqual((self.root / "shell-runs").read_text().splitlines(), ["run"] * 5)
        self.assertEqual((self.root / "probe").read_text().splitlines()[-1], "--exit")
        self.assertEqual((self.root / "autostart-runs").read_text().splitlines(),
                         ["--autostart --environment Karyo"])

    def test_wallet_handoff_only_after_unlock_and_before_clients(self):
        script = self.root / 'share/karyo/session/labwc/autostart'
        helper = self.bin / 'wallet'
        script.write_text(script.read_text().replace('/usr/libexec/karyo-linux/home-wallet', str(helper)))
        self.program('karyo-lock', '#!/bin/sh\necho unlock >> "$PROBE"\nexit "$LOCK_STATUS"\n')
        self.program('labwc', '#!/bin/sh\nexit 0\n')
        self.program('karyo-shell', '#!/bin/sh\nexit 1\n')
        self.program('date', '#!/bin/sh\necho 100\n')
        self.program('sleep', '#!/bin/sh\nexit 0\n')
        self.program('dex', '#!/bin/sh\necho "client:$PAM_KWALLET5_LOGIN" >> "$PROBE"\n')
        self.env.pop('PAM_KWALLET5_LOGIN', None)
        probe = Path(self.env['PROBE'])

        def run(status='0'):
            probe.write_text('')
            subprocess.run([str(script)], env=dict(self.env, LOCK_STATUS=status),
                           capture_output=True, timeout=5)
            return probe.read_text().splitlines()

        self.env['PAM_KWALLET5_LOGIN'] = 'fixture'
        self.assertEqual(run(), ['unlock', 'client:fixture'])
        self.program('wallet', '#!/bin/sh\necho "helper:$PAM_KWALLET5_LOGIN" >> "$PROBE"\nexit 1\n')
        self.assertEqual(run('1'), ['unlock'])
        self.assertEqual(run(), ['unlock', 'helper:fixture', 'client:'])
        del self.env['PAM_KWALLET5_LOGIN']
        self.assertEqual(run(), ['unlock', 'client:'])

    def test_standard_directories_are_ready_before_session_clients(self):
        self.env['DIRECTORY_PROBE'] = str(self.root / 'directory-order')
        self.program('xdg-user-dirs-update', '#!/bin/sh\n'
                     'test "$#" = 0 || exit 10\n'
                     'mkdir -p "$HOME/Documents"\n'
                     'echo updated >> "$DIRECTORY_PROBE"\n')
        self.program('karyo-files', '#!/bin/sh\n'
                     'test -d "$HOME/Documents" || exit 11\n'
                     'echo files >> "$DIRECTORY_PROBE"\n')
        self.program('karyo-shell', '#!/bin/sh\nexit 1\n')
        self.program('sleep', '#!/bin/sh\nexit 0\n')
        self.program('date', '#!/bin/sh\necho 100\n')
        autostart = self.root / 'share/karyo/session/labwc/autostart'
        result = subprocess.run([str(autostart)], env=self.env,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'directory-order').read_text().splitlines(),
                         ['updated', 'files'])

    def test_user_directory_update_failure_keeps_the_session_usable(self):
        config = self.root / '.config/user-dirs.dirs'
        config.parent.mkdir()
        original = b'XDG_DOCUMENTS_DIR="$HOME/My papers"\n'
        config.write_bytes(original)
        self.env['DIRECTORY_PROBE'] = str(self.root / 'directory-failure')
        self.program('xdg-user-dirs-update', '#!/bin/sh\nexit 1\n')
        self.program('karyo-files', '#!/bin/sh\necho files >> "$DIRECTORY_PROBE"\n')
        self.program('karyo-shell', '#!/bin/sh\nexit 1\n')
        self.program('sleep', '#!/bin/sh\nexit 0\n')
        self.program('date', '#!/bin/sh\necho 100\n')
        autostart = self.root / 'share/karyo/session/labwc/autostart'
        result = subprocess.run([str(autostart)], env=self.env,
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertIn('could not update standard user directories', result.stderr)
        self.assertEqual(config.read_bytes(), original)
        self.assertEqual((self.root / 'directory-failure').read_text().splitlines(), ['files'])

    def test_protected_start_requires_backend_capability(self):
        self.program("karyo-lock", "#!/bin/sh\nexit 3\n")
        self.program("labwc", "#!/bin/sh\necho 'Usage: stock backend'\n")
        result = self.run_launcher()
        self.assertEqual(result.returncode, 1)
        self.assertIn("requires labwc --startup-lock", result.stderr)
        self.assertFalse((self.root / "probe").exists())
        self.program("labwc", '''#!/bin/sh
if [ "$1" = --help ]; then echo 'Usage: --startup-lock'; exit 0; fi
printf '%s\\n' "$@" > "$PROBE"
''')
        self.assertEqual(self.run_launcher().returncode, 0)
        self.assertEqual((self.root / "probe").read_text().splitlines()[0], "--startup-lock")

    def test_encrypted_entry_uses_runtime_log_before_home_unlock(self):
        self.program("karyo-lock", "#!/bin/sh\nexit 4\n")
        self.env['XDG_STATE_HOME'] = '/proc/karyo-unwritable-encrypted-home'
        self.program("labwc", "#!/bin/sh\nif [ \"$1\" = --help ]; then echo --startup-lock; exit 0; fi\nprintf '%s' \"$1\" > \"$PROBE\"\n")
        result = self.run_launcher()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'probe').read_text(), '--startup-lock')
        self.assertTrue((self.root / 'karyo-encrypted-entry/session.log').exists())

    def test_invalid_protection_does_not_start_compositor(self):
        self.program("karyo-lock", "#!/bin/sh\nexit 1\n")
        result = self.run_launcher()
        self.assertEqual(result.returncode, 1)
        self.assertIn("protection policy is unavailable", result.stderr)
        self.assertFalse((self.root / "probe").exists())

    def test_startup_auth_failure_never_launches_session_clients(self):
        self.program("karyo-lock", '#!/bin/sh\nprintf "%s\\n" "$*" > "$PROBE"\nexit 1\n')
        self.program("labwc", '#!/bin/sh\nprintf "%s\\n" "$*" >> "$PROBE"\n')
        for program in ("xdg-user-dirs-update", "karyo-shell", "karyo-files", "dex", "dbus-update-activation-environment", "karyo-application-catalog", "karyo-profile-clipboard", "karyo-vmware-agent"):
            self.program(program, '#!/bin/sh\necho forbidden >> "$FORBIDDEN_PROBE"\n')
        self.env["FORBIDDEN_PROBE"] = str(self.root / "forbidden")
        autostart = self.root / "share/karyo/session/labwc/autostart"
        result = subprocess.run([str(autostart)], env=self.env, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.root / "probe").read_text().splitlines(), ["--on-start", "--exit"])
        self.assertFalse((self.root / "forbidden").exists())

    def test_role_catalog_environment_reaches_session_clients_after_authentication(self):
        self.env["CATALOG_PROBE"] = str(self.root / "catalog-client")
        self.env["BUS_PROBE"] = str(self.root / "catalog-bus")
        self.env["CLIPBOARD_PROBE"] = str(self.root / "catalog-clipboard")
        self.env["XDG_DATA_DIRS"] = "/vendor/share:/usr/share"
        self.env["XDG_CONFIG_DIRS"] = "/vendor/config:/etc/xdg"
        self.program("karyo-application-catalog", '#!/bin/sh\nprintf "%s/catalog with spaces" "$XDG_RUNTIME_DIR"\n')
        self.program("karyo-files", '#!/bin/sh\nprintf "%s\\n" "$XDG_DATA_DIRS" "$XDG_CONFIG_DIRS" > "$CATALOG_PROBE"\n')
        self.program("dbus-update-activation-environment", '#!/bin/sh\nprintf "%s\\n" "$@" > "$BUS_PROBE"\n')
        self.program("karyo-profile-clipboard", '#!/bin/sh\nprintf "%s\\n" "$XDG_DATA_DIRS" "$XDG_CONFIG_DIRS" > "$CLIPBOARD_PROBE"\n')
        self.program("karyo-shell", "#!/bin/sh\nexit 1\n")
        self.program("date", "#!/bin/sh\necho 100\n")
        self.program("sleep", "#!/bin/sh\nexit 0\n")
        autostart = self.root / "share/karyo/session/labwc/autostart"
        result = subprocess.run([str(autostart)], env=self.env, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        base = str(self.root / "catalog with spaces")
        self.assertEqual((self.root / "catalog-client").read_text().splitlines(),
                         [base+"/share:/vendor/share:/usr/share", base+"/config:/vendor/config:/etc/xdg"])
        self.assertEqual((self.root / "catalog-bus").read_text().splitlines()[-2:],
                         ["XDG_DATA_DIRS", "XDG_CONFIG_DIRS"])
        self.assertEqual((self.root / "catalog-clipboard").read_text().splitlines(),
                         (self.root / "catalog-client").read_text().splitlines())

    def test_optional_vmware_mask_is_session_local_and_precedes_autostart(self):
        self.env['XDG_CONFIG_DIRS']='/existing/config:/etc/xdg'
        self.env['VMWARE_PROBE']=str(self.root/'vmware-probe')
        self.env['DEX_PROBE']=str(self.root/'dex-probe')
        self.program('karyo-vmware-agent', "#!/bin/sh\nif [ \"$*\" = --config-directory ]; then echo '/karyo/vmware config'; else printf '%s\\n' \"$XDG_CONFIG_DIRS\" > \"$VMWARE_PROBE\"; fi\n")
        self.program('dex', "#!/bin/sh\nprintf '%s\\n' \"$XDG_CONFIG_DIRS\" > \"$DEX_PROBE\"\n")
        self.program('karyo-shell', '#!/bin/sh\nexit 1\n')
        self.program('date', '#!/bin/sh\necho 100\n')
        self.program('sleep', '#!/bin/sh\nexit 0\n')
        result=subprocess.run([str(self.root/'share/karyo/session/labwc/autostart')],env=self.env,capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        expected='/karyo/vmware config:/existing/config:/etc/xdg'
        self.assertEqual((self.root/'vmware-probe').read_text().strip(),expected)
        self.assertEqual((self.root/'dex-probe').read_text().strip(),expected)

    def test_invalid_optional_catalog_never_starts_normal_clients(self):
        self.env["FORBIDDEN_PROBE"] = str(self.root / "forbidden")
        self.program("karyo-application-catalog", "#!/bin/sh\nexit 1\n")
        self.program("labwc", '#!/bin/sh\nprintf "%s\\n" "$*" > "$PROBE"\n')
        for name in ("karyo-files", "dex", "karyo-shell", "dbus-update-activation-environment", "karyo-profile-clipboard", "karyo-vmware-agent"):
            self.program(name, '#!/bin/sh\necho forbidden >> "$FORBIDDEN_PROBE"\n')
        autostart = self.root / "share/karyo/session/labwc/autostart"
        result = subprocess.run([str(autostart)], env=self.env, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.root / "probe").read_text().strip(), "--exit")
        self.assertFalse((self.root / "forbidden").exists())

    def test_private_bus_fallback_and_argument_validation(self):
        self.program("dbus-run-session", """#!/bin/sh
[ "$1" = -- ] && shift
export DBUS_SESSION_BUS_ADDRESS=unix:path=/fixture
exec "$@"
""")
        self.env.pop("DBUS_SESSION_BUS_ADDRESS")
        self.assertEqual(self.run_launcher().returncode, 7)
        self.assertEqual(self.run_launcher("--unknown").returncode, 2)


if __name__ == "__main__":
    unittest.main()
