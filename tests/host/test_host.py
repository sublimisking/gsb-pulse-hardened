"""Bridge, single instance, tray and host wiring without a window."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import re
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from host_fakes import SNAPSHOT, FakeService
from webview.util import js_bridge_call

import host.app as app
from host import instance as instance_module
from host.bridge import SERVICE_METHODS, build_bridge
from host.instance import SingleInstance
from host.tray import STATUS_COLORS, TrayController
from pulse.store.log import AppLog

UI = Path(app.__file__).resolve().parent.parent / "ui"


@pytest.fixture
def service(tmp_path):
    return FakeService(lambda *_: None, data_dir=tmp_path)


# ── Bridge ──────────────────────────────────────────────────────────────────


def test_attribute_walk_from_the_bridge_never_reaches_the_service(service):
    """Follows every attribute, underscore names included, as pywebview's getattr would."""
    table = build_bridge(service, {})
    forbidden = {id(service), id(service.vault), id(service.data)}
    seen, level = set(), list(table.values())
    assert all(type(function) is types.FunctionType for function in level)
    for _ in range(3):
        following = []
        for obj in level:
            for name in dir(obj):
                try:
                    value = getattr(obj, name)
                except Exception:
                    continue
                assert id(value) not in forbidden and getattr(value, "__self__", None) is not service, name
                if id(value) not in seen:
                    seen.add(id(value))
                    following.append(value)
        level = following


def test_pywebview_resolves_exact_names_only(service):
    """The installed pywebview's own resolver, with no API object behind it."""
    answers = []
    window = SimpleNamespace(
        _functions=build_bridge(service, {}), _js_api=None, evaluate_js=lambda script: answers.append(script)
    )
    for name in ("connect.__closure__", "connect.__globals__.get", "service.vault.get_account_credentials", "vault"):
        js_bridge_call(window, name, [], "1")
    js_bridge_call(window, "get_logs", [], "1")
    deadline = time.monotonic() + 5
    while not answers and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(answers) == 1 and '["get_logs"]' in answers[0]
    assert service.calls == [("get_logs",)]


def test_every_method_the_page_calls_exists():
    script = "".join(file.read_text(encoding="utf-8") for file in UI.glob("*.js"))
    called = set(re.findall(r"api\(\)\.(\w+)", script))
    host_functions = {"request_admin_relaunch", "open_portal_browser", "open_feedback_page", "show_log_file"}
    assert called and called <= set(SERVICE_METHODS) | host_functions
    assert "open_release_url" not in script


def test_ui_never_mentions_edevlet():
    """The app has nothing to do with e-Devlet and must not look like it."""
    for file in UI.iterdir():
        text = file.read_text(encoding="utf-8").lower()
        assert "e-devlet" not in text and "edevlet" not in text, file.name


@pytest.mark.parametrize("name, args", [
    ("connect", [5]), ("connect", ["a", "b"]), ("resolve_kick", []), ("resolve_kick", ["true"]),
    ("set_auto_logout", [True]), ("set_auto_logout", ["30"]), ("update_settings", [[]]),
    ("add_account", ["a", None, "p"]), ("get_state", [1]),
])
def test_wrong_arguments_are_refused(service, name, args):
    assert build_bridge(service, {})[name](*args) == {"ok": False, "message": "Geçersiz istek."}
    assert service.calls == []


def test_defaults_match_the_documented_signatures(service):
    table = build_bridge(service, {})
    table["connect"]()
    table["resolve_kick"](True)
    table["connect_modem"]("GSBWIFI", "aa")
    table["add_account"]("Ana", "1", " p ")
    table["update_account"]("a1", "Yeni")
    assert service.calls == [
        ("connect", None), ("resolve_kick", True, False), ("connect_modem", "GSBWIFI", "aa", False),
        ("add_account", "Ana", "1", " p ", True), ("update_account", "a1", "Yeni", "", ""),
    ]


def test_exceptions_become_answers_and_are_logged(service, caplog):
    logging.getLogger("pulse").propagate = True
    service.answers["connect"] = ValueError("ayrıntı")
    answer = build_bridge(service, {})["connect"](None)
    assert answer["ok"] is False and "ayrıntı" not in answer["message"]
    assert "connect" in caplog.text


# ── Single instance ─────────────────────────────────────────────────────────


@pytest.fixture
def name():
    return f"GSBPulse_Test_{time.time_ns()}"


def test_second_start_asks_the_first_to_show(name):
    first, second = SingleInstance(name), SingleInstance(name)
    shown = threading.Event()
    assert first.acquire()
    first.listen(shown.set)
    assert not second.acquire()
    assert shown.wait(5)
    first.release()
    assert second.acquire()
    second.release()


def test_null_mutex_handle_means_already_running(name, monkeypatch):
    monkeypatch.setattr(instance_module._kernel32, "CreateMutexW", lambda *_: None)
    assert not SingleInstance(name).acquire()


def test_relaunched_copy_waits_for_the_old_one(name):
    old, new = SingleInstance(name), SingleInstance(name)
    shown = threading.Event()
    assert old.acquire()
    old.listen(shown.set)
    old.announce_handover()
    threading.Timer(0.5, old.release).start()
    assert new.acquire()
    new.release()


# ── Tray ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("status, line", [
    ("connected", "Durum: Bağlı + WARP"), ("connected_no_portal", "Durum: Bağlı + WARP"),
    ("authenticated_limited", "Durum: İnternet yavaş"), ("portal_login_needed", "Durum: Giriş gerekli"),
    ("connecting", "Durum: İşlem sürüyor…"), ("online_non_gsb", "Durum: Başka ağdasınız"),
    ("offline", "Durum: Bağlantı yok"),
])
def test_tray_tooltip_and_colour(status, line):
    tray = TrayController(*[lambda: None] * 5)
    tray._icon = SimpleNamespace(title="", icon=None)
    tray.update({**SNAPSHOT, "overall_status": status, "warp": {"connected": True}})
    assert tray._icon.title == f"GSB Pulse\n{line}\nKota: 20,0 GB kaldı, toplam 32,0 GB"
    assert status in STATUS_COLORS and tray._icon.icon is not None


# ── Host ────────────────────────────────────────────────────────────────────


class FakeWindow:
    def __init__(self, index, functions, *, hidden, may_close, on_visibility, on_loaded):
        self.index, self.functions, self.hidden, self.may_close = index, functions, hidden, may_close
        self.on_visibility, self.on_loaded = on_visibility, on_loaded
        self.scripts, self.closed = [], threading.Event()

    def run_js(self, script):
        self.scripts.append(script)

    def wait_shown(self, _timeout):
        return True

    def show(self):
        self.on_visibility(True)

    def close(self):
        self.closed.set()


class FakeInstance:
    def __init__(self):
        self.log = []

    def announce_handover(self):
        self.log.append("announce")

    def cancel_handover(self):
        self.log.append("cancel")


@pytest.fixture
def make_host(monkeypatch, tmp_path):
    monkeypatch.setattr(app, "MainWindow", FakeWindow)
    hosts = []

    def make(**options):
        host = app.Host(FakeService, FakeInstance(), data_dir=tmp_path, **options)
        host.notes = []
        host.tray.notify = lambda *note: host.notes.append(note)
        hosts.append(host)
        return host

    yield make
    for host in hosts:
        host.pump.close()


def wait_for(condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert condition()


def test_relaunch_declined_keeps_running(make_host):
    host = make_host(is_admin=lambda: False, run_elevated=lambda *_: False)
    assert host.request_admin_relaunch()["ok"] is False
    assert host._instance.log == ["announce", "cancel"] and not host._quitting


def test_relaunch_starts_an_independent_one_file_instance(make_host, monkeypatch):
    """PyInstaller one-file: the environment is reset before the new process is started."""
    monkeypatch.setenv("PYINSTALLER_RESET_ENVIRONMENT", "0")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    started = []

    def run_elevated(program, parameters):
        started.append((program, parameters, os.environ["PYINSTALLER_RESET_ENVIRONMENT"]))
        return True

    host = make_host(is_admin=lambda: False, run_elevated=run_elevated)
    assert host.request_admin_relaunch()["ok"] is True
    assert started == [(sys.executable, "", "1")]
    assert host.window.closed.wait(5)


def test_relaunch_accepted_quits_cleanly(make_host):
    host = make_host(is_admin=lambda: False, run_elevated=lambda *_: True)
    assert host.request_admin_relaunch()["ok"] is True
    assert host.window.closed.wait(5) and host._quitting
    assert host._instance.log == ["announce"]


def test_relaunch_when_already_elevated_does_not_exit(make_host):
    host = make_host(is_admin=lambda: True, run_elevated=lambda *_: pytest.fail("must not elevate"))
    assert host.request_admin_relaunch()["ok"] is True
    assert host._instance.log == []


def test_close_decision(make_host):
    host = make_host()
    assert host._may_close(session_ending=False) is False
    assert host._may_close(session_ending=True) is True and not host._quitting
    host.service.data["settings"]["minimize_to_tray"] = False
    assert host._may_close(session_ending=False) is True and host._quitting


def test_nothing_is_sent_while_hidden(make_host):
    host = make_host(minimized=True)
    assert host.service.visible == [False]
    host.window.on_loaded()
    host.emit("log", {"message": "gizliyken"})
    host.emit("state", host.service.snapshot())
    host.show()
    wait_for(lambda: any('"state"' in script for script in host.window.scripts))
    assert host.service.visible == [False, True]
    assert not any("gizliyken" in script for script in host.window.scripts)


def test_only_the_latest_state_is_sent(make_host):
    host = make_host()
    release, scripts = threading.Event(), []

    def slow(script):
        scripts.append(script)
        release.wait(5)

    host.window.run_js = slow
    host.window.on_loaded()
    wait_for(lambda: scripts)
    for number in range(5):
        host.emit("bandwidth", {"n": number})
        host.emit("log", {"n": number})
    release.set()
    wait_for(lambda: any('Event("bandwidth"' in script for script in scripts))
    assert [script for script in scripts if 'Event("bandwidth"' in script] == [
        'window.__pulseEvent && window.__pulseEvent("bandwidth", {"n": 4});'
    ]
    assert sum('Event("log"' in script for script in scripts) == 5


@pytest.mark.parametrize("enabled", [True, False])
def test_kick_prompt_opens_the_window_and_notifies_if_allowed(make_host, enabled):
    host = make_host(minimized=True)
    host.service.data["settings"]["notifications"] = enabled
    host.window.on_loaded()
    host.emit("kick_prompt", {"device_summary": "Telefon"})
    host.emit("notify", {"title": "GSB Pulse", "message": "Bağlandı"})
    wait_for(lambda: any('"kick_prompt"' in script for script in host.window.scripts))
    assert sorted(note[0] for note in host.notes) == (["Başka bir cihazınız bağlı", "GSB Pulse"] if enabled else [])


def test_links_open_only_fixed_addresses(make_host):
    opened = []
    host = make_host(open_url=opened.append)
    host.window.functions["open_portal_browser"]()
    host.window.functions["open_feedback_page"]()
    assert opened[0] == "https://wifi.gsb.gov.tr"
    assert opened[1].startswith("https://github.com/UruxUs/gsb-pulse/issues/new?title=%5BMasa%C3%BCst%C3%BC%20v3.1.1%5D")
    assert "test%20%26%20deneme" in opened[1]


def test_log_file_is_selected_in_explorer(make_host):
    commands = []
    host = make_host(popen=commands.append)
    assert host.show_log_file()["ok"] is False
    path = host.service.log_path()
    path.parent.mkdir()
    path.write_text("x")
    assert host.show_log_file()["ok"] is True
    windows = ctypes.create_unicode_buffer(260)
    ctypes.WinDLL("kernel32").GetWindowsDirectoryW(windows, 260)
    assert commands[0].casefold() == f'"{windows.value}\\explorer.exe" /select,"{path}"'.casefold()


def test_restore_dns_opens_no_window(monkeypatch, guard):
    seen = []
    monkeypatch.setattr("pulse.system.dns.restore_dns_entry", lambda path: seen.append(path) or 1)
    monkeypatch.setattr(app, "SingleInstance", lambda: pytest.fail("must not start the app"))
    assert app.main(["--restore-dns"]) == 1
    assert seen[0].parent == guard.data_dir


@pytest.mark.parametrize("where", ["main", "thread"])
def test_n05_f010_crash_reaches_the_log_before_it_closes(make_host, tmp_path, where):
    class Logged(FakeService):
        def start(self):
            self.app_log = AppLog(tmp_path / "logs")
            self.app_log.install_exception_hooks()

        def stop(self):
            self.app_log.close()

    def crash():
        local = "DEGISKEN-" + "DEGERI"
        raise RuntimeError("pencere yok" if local else "")

    def window_start():
        if where == "main":
            crash()
        thread = threading.Thread(target=crash)
        thread.start()
        thread.join()

    host = make_host()
    host._instance.listen = lambda _show: None
    host._instance.release = lambda: None
    host.service = Logged(host.emit, data_dir=tmp_path)
    host.tray.start = host.tray.stop = lambda: None
    host.window.start = window_start
    with pytest.raises(RuntimeError) if where == "main" else contextlib.nullcontext():
        host.run()
    text = (tmp_path / "logs" / "pulse.log").read_text(encoding="utf-8")
    assert "pencere yok" in text and "Traceback" in text and "DEGISKEN-DEGERI" not in text


def test_s10_import_toast_names_the_plaintext_file_left_behind():
    script = (UI / "app.js").read_text(encoding="utf-8")
    body = script[script.index("async function doImportLegacy"):script.index("btn-import-legacy")]
    assert "source_path" in body and "silinmedi" in body
