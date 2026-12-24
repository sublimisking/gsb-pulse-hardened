"""Is the original GSB Pulse running? Both apps would sign in to the same portal session."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

MUTEX = "Global\\GSBPulse_SingleInstance_Mutex_v1"

_SYNCHRONIZE = 0x00100000
_ACCESS_DENIED = 5

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenMutexW.restype = wintypes.HANDLE
_kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def is_running(name: str = MUTEX) -> bool:
    handle = _kernel32.OpenMutexW(_SYNCHRONIZE, False, name)
    if not handle:
        return ctypes.get_last_error() == _ACCESS_DENIED  # it exists, but was started as administrator
    _kernel32.CloseHandle(handle)
    return True
