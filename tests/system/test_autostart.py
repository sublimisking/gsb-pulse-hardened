import contextlib

import pytest

from pulse.system.autostart import RUN_KEY, VALUE_NAME, Autostart


class Registry:
    HKEY_CURRENT_USER, KEY_QUERY_VALUE, KEY_SET_VALUE, REG_SZ = "HKCU", 1, 2, 1

    def __init__(self, denied=False):
        self.values, self.denied = {}, denied

    def OpenKey(self, root, path, reserved, access):
        assert (root, path) == ("HKCU", RUN_KEY)
        if self.denied:
            raise PermissionError(13, "denied", None, 5)
        return contextlib.nullcontext(self.values)

    CreateKeyEx = OpenKey

    def QueryValueEx(self, key, name):
        if name not in key:
            raise FileNotFoundError
        return key[name], 1

    def SetValueEx(self, key, name, reserved, kind, value):
        key[name] = value

    def DeleteValue(self, key, name):
        if name not in key:
            raise FileNotFoundError
        del key[name]


def make(registry, installed=True):
    return Autostart(r"C:\Program Files\GSB Pulse\GSBPulse.exe", installed, registry)


def test_round_trip_is_quoted_and_minimized():
    registry = Registry()
    auto = make(registry)
    assert not auto.is_enabled()
    assert auto.set_enabled(True)["ok"] and auto.is_enabled()
    assert registry.values == {VALUE_NAME: r'"C:\Program Files\GSB Pulse\GSBPulse.exe" --minimized'}
    assert auto.set_enabled(False)["ok"] and not auto.is_enabled()
    assert auto.set_enabled(False)["ok"]


@pytest.mark.parametrize("enabled", [True, False])
def test_registry_failure_is_reported(enabled):
    result = make(Registry(denied=True)).set_enabled(enabled)
    assert result == {"ok": False, "message": "Windows başlangıç ayarı yazılamadı (kod=5)."}


def test_source_run_is_not_registered():
    registry = Registry()
    assert not make(registry, installed=False).set_enabled(True)["ok"] and not registry.values


def test_b24_stale_value_is_rewritten_only_when_packaged_and_on():
    old = r'"C:\Old\GSBPulse.exe"'
    for installed, start, end in [
        (True, {VALUE_NAME: old}, {VALUE_NAME: r'"C:\Program Files\GSB Pulse\GSBPulse.exe" --minimized'}),
        (False, {VALUE_NAME: old}, {VALUE_NAME: old}),
        (True, {}, {}),
    ]:
        registry = Registry()
        registry.values.update(start)
        make(registry, installed).repair()
        assert registry.values == end
