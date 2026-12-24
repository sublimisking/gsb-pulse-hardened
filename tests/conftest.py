"""Safety guard: no test may change this PC or leave loopback.

An audit hook is installed once and stays armed for the whole run, threads included.
"""

from __future__ import annotations

import ctypes
import ipaddress
import os
import sys
from types import SimpleNamespace

import pytest


class GuardViolation(BaseException):
    """BaseException so that `except Exception` in product code cannot swallow it."""


_violations: list[str] = []
_REAL_DATA_DIR = os.path.normcase(os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "GSBPulse"))  # also a prefix of ours

_BLOCKED_EVENTS = {
    "subprocess.Popen", "_winapi.CreateProcess", "os.system", "os.startfile", "os.startfile/2",
    "os.spawn", "os.exec",
    "winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue", "winreg.SetValue",
    "winreg.SaveKey", "winreg.LoadKey",
}
_BLOCKED_FUNCTIONS = {
    "shell32": ["ShellExecuteW", "ShellExecuteA", "ShellExecuteExW", "ShellExecuteExA"],
    "kernel32": ["CreateProcessW", "CreateProcessA", "WinExec"],
    "advapi32": ["CreateProcessAsUserW", "CreateProcessWithLogonW", "RegCreateKeyExW", "RegSetValueExW",
                 "RegSetValueExA", "RegSetKeyValueW", "RegDeleteKeyW", "RegDeleteKeyExW", "RegDeleteValueW"],
    "wlanapi": ["WlanConnect", "WlanDisconnect", "WlanSetProfile", "WlanDeleteProfile", "WlanSetInterface",
                "WlanSetProfileList", "WlanSetProfilePosition", "WlanSetProfileXmlUserData"],
    "iphlpapi": ["SetInterfaceDnsSettings", "SetIpInterfaceEntry"],
}


_BLOCKED_NAMES = {name for names in _BLOCKED_FUNCTIONS.values() for name in names}
_original_getitem = ctypes.CDLL.__getitem__


class _Blocked:
    """Stands in for a forbidden DLL function; argtypes and restype can still be set."""

    def __init__(self, name):
        self.name = name

    def __call__(self, *args):
        _violate(self.name)


def _getitem(library, name):
    return _Blocked(name) if name in _BLOCKED_NAMES else _original_getitem(library, name)


ctypes.CDLL.__getitem__ = _getitem  # WinDLL, windll and attribute access all go through it


def _is_loopback(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def _violate(what: str):
    _violations.append(what)
    raise GuardViolation(f"test safety guard blocked: {what}")


def _audit(event: str, args: tuple) -> None:
    if event in _BLOCKED_EVENTS:
        _violate(event)
    elif event == "ctypes.dlsym":  # function prototypes bypass __getitem__
        if args[1] in _BLOCKED_NAMES:
            _violate(args[1])
    elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        address = args[1]
        if isinstance(address, tuple) and not _is_loopback(address[0]):
            _violate(f"{event} {address[0]}")
    elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
        if not _is_loopback(args[0]):
            _violate(f"{event} {args[0]}")
    elif event in ("open", "os.rename", "os.remove", "os.mkdir", "os.rmdir"):
        for path in args[:2]:
            if isinstance(path, (str, bytes, os.PathLike)):
                text = os.fsdecode(path)
                if "gsbpulse" in text.lower() and os.path.normcase(os.path.abspath(text)).startswith(_REAL_DATA_DIR):
                    _violate(f"{event} in the real data directory")


sys.addaudithook(_audit)


@pytest.fixture(autouse=True)
def guard(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    appdata = profile / "AppData" / "Roaming"
    appdata.mkdir(parents=True)
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(profile / "AppData" / "Local"))
    monkeypatch.setenv("USERPROFILE", str(profile))
    monkeypatch.setenv("HOME", str(profile))
    _violations.clear()
    yield SimpleNamespace(
        Violation=GuardViolation, seen=_violations, data_dir=appdata / "GSBPulseHardened",
        original_data_dir=appdata / "GSBPulse", real_data_dir=_REAL_DATA_DIR,
    )
    if _violations:
        blocked = ", ".join(_violations)
        _violations.clear()
        pytest.fail(f"test safety guard blocked: {blocked}")
