"""The mutex of the original app, under a test name."""

import ctypes
import time

from pulse.system import original


def test_mutex_is_seen_while_it_exists():
    kernel32 = original._kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    name = f"Global\\GSBPulse_Test_{time.time_ns()}"
    assert not original.is_running(name)
    handle = kernel32.CreateMutexW(None, False, ctypes.c_wchar_p(name))
    assert original.is_running(name)
    kernel32.CloseHandle(ctypes.c_void_p(handle))
    assert not original.is_running(name)


def test_a_copy_started_as_administrator_counts(monkeypatch):
    monkeypatch.setattr(original._kernel32, "OpenMutexW", lambda *_: ctypes.set_last_error(5) and None)
    assert original.is_running()


def test_name_is_the_one_the_original_uses():
    assert original.MUTEX == "Global\\GSBPulse_SingleInstance_Mutex_v1"
