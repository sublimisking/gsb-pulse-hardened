"""Single instance: a second start asks the first one to show itself."""

from __future__ import annotations

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes

NAME = "GSBPulseHardened_SingleInstance_Mutex_v1"

_ALREADY_EXISTS = 183
_EVENT_MODIFY_STATE = 0x0002
_INFINITE = 0xFFFFFFFF
_ASFW_ANY = 0xFFFFFFFF
# Interactive users may set the event, also from a normal process when this one was started as administrator.
_SHOW_SDDL = "D:(A;;GA;;;OW)(A;;GA;;;SY)(A;;0x100002;;;IU)S:(ML;;NW;;;ME)"

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenEventW.restype = wintypes.HANDLE
_kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.LocalFree.argtypes = [wintypes.LPVOID]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("descriptor", wintypes.LPVOID), ("inherit", wintypes.BOOL)]


def _create_show_event(name: str) -> int | None:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    descriptor = wintypes.LPVOID()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        ctypes.c_wchar_p(_SHOW_SDDL), 1, ctypes.byref(descriptor), None
    ):
        return None
    attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
    try:
        return _kernel32.CreateEventW(ctypes.byref(attributes), False, False, name)
    finally:
        _kernel32.LocalFree(descriptor)


class SingleInstance:
    def __init__(self, name: str = NAME) -> None:
        self._mutex_name = f"Global\\{name}"
        self._show_name = f"Local\\{name}_Show"
        self._mutex: int | None = None
        self._show: int | None = None
        self._stopped = False

    def acquire(self) -> bool:
        """False if another instance runs; it has then been asked to show itself."""
        if not self._try_acquire():
            self._signal_show()
            return False
        self._show = _create_show_event(self._show_name)
        return True

    def _try_acquire(self) -> bool:
        handle = _kernel32.CreateMutexW(None, False, self._mutex_name)
        exists = ctypes.get_last_error() == _ALREADY_EXISTS
        if handle and not exists:
            self._mutex = handle
            return True
        if handle:
            _kernel32.CloseHandle(handle)
        return False  # a null handle means a copy started as administrator owns it

    def _signal_show(self) -> None:
        handle = _kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, self._show_name)
        if handle:
            ctypes.WinDLL("user32").AllowSetForegroundWindow(wintypes.DWORD(_ASFW_ANY))
            _kernel32.SetEvent(handle)
            _kernel32.CloseHandle(handle)

    def listen(self, on_show: Callable[[], None]) -> None:
        if self._show:
            threading.Thread(target=self._listen, args=(on_show,), daemon=True, name="pulse-show").start()

    def _listen(self, on_show: Callable[[], None]) -> None:
        while _kernel32.WaitForSingleObject(self._show, _INFINITE) == 0 and not self._stopped:
            on_show()

    def release(self) -> None:
        self._stopped = True
        if self._show:
            _kernel32.SetEvent(self._show)  # wakes the listener; Windows closes the handle at exit
        if self._mutex:
            _kernel32.CloseHandle(self._mutex)
            self._mutex = None
