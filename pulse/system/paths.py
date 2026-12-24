"""Absolute paths of system programs and the data directory."""

from __future__ import annotations

import ctypes
import os
import winreg
from collections.abc import Mapping
from pathlib import Path

APP_DIR_NAME = "GSBPulseHardened"
ORIGINAL_DIR_NAME = "GSBPulse"  # only ever read, once (pulse/store/takeover.py)


def data_dir(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_DIR_NAME


def system_dir() -> Path:
    """System32 as Windows reports it, not as PATH or environment variables say."""
    buffer = ctypes.create_unicode_buffer(32768)
    if not ctypes.WinDLL("kernel32").GetSystemDirectoryW(buffer, len(buffer)):
        raise OSError("GetSystemDirectoryW failed")
    return Path(buffer.value)


def system_exe(name: str) -> Path:
    return system_dir() / name


def powershell_exe() -> Path:
    return system_dir() / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def program_files() -> Path:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion") as key:
        return Path(winreg.QueryValueEx(key, "ProgramFilesDir")[0])


def warp_cli() -> Path | None:
    """warp-cli only from its install directory."""
    path = program_files() / "Cloudflare" / "Cloudflare WARP" / "warp-cli.exe"
    return path if path.is_file() else None
