"""The log is sent to a helper when something fails: a whole bad day must leave no personal data in it.

Real service and portal client against the fake portal. Run with `-s` to see the hit counts per file.
"""

import functools
import sys
import threading
from urllib.parse import quote, quote_plus

import pytest

from host.bridge import build_bridge
from pulse import service as service_module
from pulse.store.log import AppLog
from tests.engine.engine_fakes import Time, dorm
from tests.fakeportal import FakePortal

SECRETS = {
    "TC number": "98765432108",
    "password": "Zq9!Gizli&Parola 7",
    "wrong password": "Yanlis#Deneme+42",
    "owner name": "DENEME ORNEKOGLU",
    "account label": "Odamdaki Hesap",
    "MAC": "de:ad:be:ef:12:34",
    "MAC with dashes": "DE-AD-BE-EF-56-78",
    "Wi-Fi BSSID": "0a:1b:2c:3d:4e:5f",
    "IPv4": "10.77.88.99",
    "public IPv4": "85.99.131.7",
    "IPv6": "fe80::1c2d:3e4f:5a6b",
    "other device IP": "10.22.4.18",
    "Windows user name": "Deneme O'Kisi",
}


def crash_text() -> str:
    """The worst an exception message could carry."""
    s = SECRETS
    path = "C:\\Users\\" + s["Windows user name"] + "\\AppData\\Local\\x.py"
    return " | ".join([*(v for k, v in s.items() if k != "Windows user name"), path, repr({"p": path}),
                       f"j_password={quote_plus(s['password'])}", quote(s["owner name"])])


def hits(text: str) -> dict[str, int]:
    text = text.lower()
    found = {}
    for name, value in SECRETS.items():
        forms = {value, quote(value, safe=""), quote_plus(value)}
        if name == "Windows user name":
            forms |= {"Deneme O", "Kisi"}  # also a half-hidden name
        found[name] = sum(text.count(form.lower()) for form in forms)
    return found


def test_a_bad_day_leaves_no_personal_data(tmp_path, monkeypatch):
    monkeypatch.setattr(service_module, "AppLog", functools.partial(AppLog, max_bytes=4000, files=40))
    for hook, name in ((sys, "excepthook"), (threading, "excepthook")):
        monkeypatch.setattr(hook, name, getattr(hook, name))
    tc, password, owner, label = (SECRETS[k] for k in ("TC number", "password", "owner name", "account label"))
    time = Time()
    with FakePortal(clock=time.clock, owner=owner, accounts={tc: password}) as portal:
        world = dorm(tmp_path, portal, time)
        world.wifi.bssid = SECRETS["Wi-Fi BSSID"]
        service, engine = world.service, world.engine
        engine.start = lambda: None
        try:
            service.start()
            account = world.add(label, tc, password)

            assert service.connect()["ok"]  # login
            world.run(30)
            service.disconnect()

            service.update_account(account, password=SECRETS["wrong password"])
            assert not service.connect()["ok"]  # wrong password
            service.update_account(account, password=password)

            portal.login_device("telefon", tc)  # device switch
            assert service.connect()["status"] == "needs_kick_confirmation"
            assert service.resolve_kick(True)["ok"]
            service.connect_modem("GSBWIFI", SECRETS["Wi-Fi BSSID"], True)

            portal.scenario.packages = [("general", 32768.0, 100.0)]  # quota
            world.run(400)
            assert any(n["title"] == "Kotanız azaldı" for n in world.of("notify"))
            assert service.disconnect()["ok"]  # logout

            def crash(creds=None, *args, **kwargs):
                on_the_stack = (tc, password, owner, label)
                raise RuntimeError(crash_text()) from KeyError(on_the_stack[1])

            engine.portal.login = crash
            assert service.connect()["status"] == "error"  # inside an operation
            thread = threading.Thread(target=crash, name="pulse-test")
            thread.start()
            thread.join()
            try:
                crash()
            except RuntimeError:
                sys.excepthook(*sys.exc_info())  # the main thread
            probes, world.probes.answer = world.probes.answer, crash
            engine._next_check = float("-inf")
            world.run(30)  # a background check
            world.probes.answer = probes
            build_bridge(world.service, {"boom": crash})["boom"]()

            outputs = {path.name: path.read_text("utf-8") for path in sorted(service.log_path().parent.iterdir())}
            raw = "".join(outputs.values())
            outputs["Tanı Kopyala"] = service.get_sanitized_diagnostics()
            outputs["in-app log"] = "\n".join(e["message"] for e in service.get_logs())
        finally:
            service.stop()
            service.close_log()

    report = {name: hits(text) for name, text in outputs.items()}
    for name, found in report.items():
        print(f"{name}: {sum(found.values())} hits {({k: v for k, v in found.items() if v} or '')}")
    # the scenario really reached the log, in rotated files too
    assert len(outputs) > 4 and "RuntimeError" in raw and "Traceback" in raw and "KeyError" in raw
    assert raw.count("Beklenmeyen hata") and "İş parçacığı hatası" in raw and "Giriş yapılıyor" in raw
    assert {name: found for name, found in report.items() if any(found.values())} == {}
    assert portal.errors == [] and portal.violations == []
