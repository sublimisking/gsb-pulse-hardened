import re
import runpy
from pathlib import Path

from host.instance import NAME
from pulse.service import DNS_STATE_FILE
from pulse.system import autostart, original, paths
from pulse.version import APP_NAME, REPOSITORY

PACKAGING = Path(__file__).resolve().parents[2] / "packaging"


def test_installer_uses_the_names_in_the_code():
    script = (PACKAGING / "gsb_pulse.iss").read_text(encoding="utf-8-sig")
    assert f"AppMutex=Global\\{NAME}" in script
    assert f"{{userappdata}}\\{paths.APP_DIR_NAME}" in script
    assert f"\\{DNS_STATE_FILE}'" in script
    assert f'ValueName: "{autostart.VALUE_NAME}"' in script
    assert autostart.RUN_KEY in script
    assert '"""{app}\\{#MyAppExeName}"" --minimized"' in script


def test_own_identity_everywhere():
    """Nothing the original GSB Pulse owns may be named here, or one app would replace or remove the other."""
    script = (PACKAGING / "gsb_pulse.iss").read_text(encoding="utf-8-sig")
    assert f'#define MyAppName "{APP_NAME}"' in script and f"https://github.com/{REPOSITORY}" in script
    assert re.search(r"^AppId=\{\{[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}\}$", script, re.M)
    assert rf"DefaultDirName={{localappdata}}\Programs\{APP_NAME}" in script
    names = (NAME, autostart.VALUE_NAME, paths.APP_DIR_NAME)
    assert all(name.startswith("GSBPulseHardened") for name in names)
    assert original.MUTEX not in script and '"GSBPulse"' not in script and "GSBPULSE2026" not in script


class _Registry:
    HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, KEY_READ, KEY_WOW64_32KEY, KEY_WOW64_64KEY = 1, 2, 4, 8, 16

    def __init__(self, build):
        self.build = build

    def OpenKey(self, *_):
        if self.build is None:
            raise FileNotFoundError
        return _Key()

    def QueryValueEx(self, *_):
        return self.build, 1


class _Key:
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def test_webview2_check():
    present = runpy.run_path(str(PACKAGING / "rthook_webview2.py"))["webview2_present"]
    assert present(_Registry("139.0.3405.86"))
    assert not present(_Registry("85.0.1.0"))
    assert not present(_Registry("0.0.0.0"))
    assert not present(_Registry(None))


def test_portable_exe_is_built_from_the_same_analysis_and_hashed():
    spec = (PACKAGING / "gsb_pulse.spec").read_text(encoding="utf-8")
    assert 'executable("GSB-Pulse-Hardened-Tasinabilir", a.binaries, a.datas)' in spec and spec.count("Analysis(") == 1
    assert "GSB-Pulse-Hardened-Tasinabilir.exe" in (PACKAGING / "build.ps1").read_text(encoding="utf-8-sig")
