import logging
import threading

import pytest

from pulse.store.log import AppLog, Redactor


@pytest.fixture
def app_log(tmp_path):
    redactor = Redactor()
    redactor.add("Gizli Parola!", "Ayşe Yılmaz", "Yurt Odam")
    log = AppLog(tmp_path / "logs", redactor)
    yield log
    log.close()


# (input, text that must disappear)
SENSITIVE = [
    ("tc 12345678901 ok", "12345678901"),
    ("pw Gizli Parola! x", "Parola"),
    ("body Gizli+Parola%21", "Parola"),
    ("j_password=abc123&x=1", "abc123"),
    ("{'j_username': 'kullanici7'}", "kullanici7"),
    ("Sayın AYŞE YILMAZ", "YILMAZ"),
    ("hesap Yurt Odam", "Odam"),
    ("bssid aa:BB:cc:11:22:33 / aa-bb-cc-11-22-33", "11"),
    ("ip 10.12.34.56.", "10.12.34.56"),
    ("public 85.99.1.2:443", "85.99.1.2"),
    ("v6 fe80::1c2d:3e4f%12 and 2a02:e0:1:2:3:4:5:6", "1c2d"),
    ("v6 2a02:e0:1:2:3:4:5:6", "2a02"),
    (r"C:\Users\ali veli\AppData\x.log", "ali"),
    (r"'C:\\Users\\mehmet\\x'", "mehmet"),
    ("c:/users/mehmet/x", "mehmet"),
    ("Cookie: JSESSIONID=ABC123; other=ZZZ9", "ZZZ9"),
    ("{'JSESSIONID': 'ABC123'}", "ABC123"),
    ("<Cookie JSESSIONID=ABC123 for wifi>", "ABC123"),
    ("javax.faces.ViewState=-987:654&a=1", "987"),
    ("{'javax.faces.ViewState': 'j_id1:XYZW'}", "XYZW"),
    ('<input name="javax.faces.ViewState" id="j" value="QQQ111" />', "QQQ111"),
    ('<input value="QQQ222" name="javax.faces.ViewState">', "QQQ222"),
    ('<update id="j_id1:javax.faces.ViewState:0"><![CDATA[QQQ333]]></update>', "QQQ333"),
]


@pytest.mark.parametrize("text, secret", SENSITIVE)
def test_a03_redaction_in_messages_and_tracebacks(app_log, text, secret):
    app_log.add("info", text)
    try:
        local_value = "never-written-local"
        raise ValueError(text)
    except ValueError:
        logging.getLogger("pulse.test").exception("failed")
    written = app_log.path.read_text(encoding="utf-8")
    assert "Traceback" in written and "ValueError" in written
    needle = "aa:bb:cc" if secret == "11" else secret
    ring = " ".join(e["message"] for e in app_log.entries())
    for output in (written, ring):
        # source lines of this file and its own path legitimately appear in the traceback
        lines = [line for line in output.splitlines() if not line.startswith(("  File", "    "))]
        assert needle.lower() not in " ".join(lines).lower()
    assert "never-written-local" not in written.replace('local_value = "never-written-local"', "")


def test_fixed_dns_presets_times_and_versions_stay():
    text = "DNS 1.1.1.1, 8.8.4.4 ve 208.67.222.222 saat 12:34:56 sürüm 3.0.0 std::x"
    assert Redactor()(text) == text


def test_entries_ring_levels_and_callback(tmp_path):
    seen = []
    log = AppLog(tmp_path, on_entry=seen.append, ring=3)
    try:
        for level in ("info", "success", "warn", "error"):
            log.add(level, level)
        assert [e["level"] for e in log.entries()] == ["success", "warn", "error"]
        assert len(seen) == 4 and set(seen[0]) == {"ts", "level", "message"}
        log.clear()
        assert log.entries() == []
    finally:
        log.close()


def test_rotation_keeps_three_files(tmp_path):
    folder = tmp_path / "rotation"
    log = AppLog(folder, max_bytes=1000, files=3)
    try:
        for i in range(200):
            log.add("info", f"satır {i} " + "x" * 50)
    finally:
        log.close()
    files = sorted(p.name for p in folder.iterdir())
    assert files == ["pulse.log", "pulse.log.1", "pulse.log.2"]
    assert all(p.stat().st_size <= 1000 for p in folder.iterdir())


def test_uncaught_thread_exceptions_are_logged_redacted(app_log):
    previous = threading.excepthook
    app_log.install_exception_hooks()

    def boom():
        password_local = "local-value-xyz"
        raise RuntimeError("tc 12345678901")

    thread = threading.Thread(target=boom)
    thread.start()
    thread.join()
    written = app_log.path.read_text(encoding="utf-8")
    assert "RuntimeError: tc <tc>" in written and "12345678901'" not in written
    assert app_log.entries()[-1]["level"] == "error"
    app_log.close()
    assert threading.excepthook is previous
