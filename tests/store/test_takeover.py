"""Copying the data of the original GSB Pulse on the first start."""

import json
import os

import pytest

from pulse.store.takeover import FAILED, take_over
from pulse.store.vault import Dpapi, Vault

TCS = ("10000000146", "20000000046")


@pytest.fixture
def folders(tmp_path):
    old = tmp_path / "Roaming" / "GSBPulse"
    old.mkdir(parents=True)
    return old.with_name("GSBPulseHardened"), old


def fill(old):
    protect = Dpapi().protect
    accounts = [
        {"id": f"a{n}", "label": f"Hesap {n}", "tc_enc": protect(tc), "pw_enc": protect(f"sifre{n}")}
        for n, tc in enumerate(TCS)
    ]
    config = {"version": 2, "active_account_id": "a1", "accounts": accounts, "settings": {"theme": "light"}}
    (old / "config.json").write_text(json.dumps(config), "utf-8")
    history = [{"ts": 1, "owner": "a1", "total_mb": 100.0, "remaining_mb": 50.0}]
    (old / "quota_history.json").write_text(json.dumps(history), "utf-8")
    (old / "logs").mkdir()
    (old / "logs" / "pulse.log").write_text("eski kayıt", "utf-8")


def contents(folder):
    return {
        str(p.relative_to(folder)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
        for p in folder.rglob("*")
    }


def test_accounts_settings_and_history_are_copied_once(folders):
    new, old = folders
    fill(old)
    before = contents(old)
    message = take_over(new, old)
    assert message.startswith("Eski GSB Pulse'taki 2 hesabınız, ayarlarınız ve kota geçmişiniz buraya kopyalandı.")
    assert sorted(os.listdir(new)) == ["config.json", "quota_history.json"]
    vault = Vault(new)
    assert [vault.credentials(f"a{n}").password for n in range(2)] == ["sifre0", "sifre1"]
    assert vault.credentials().tc == TCS[1] and vault.settings()["theme"] == "kagit"
    assert vault.quota_history("a1")[0]["remaining_mb"] == 50.0 and vault.notices == []

    for number in range(2):
        vault.delete_account(f"a{number}")
    assert take_over(new, old) == "" and Vault(new).accounts() == []  # never a second time
    assert contents(old) == before
    assert sorted(os.listdir(new.parent)) == ["GSBPulse", "GSBPulseHardened"]


@pytest.mark.parametrize("content", [b"", b"{bozuk", b"[]", b'{"accounts": 5}', b"\xff\xfe\x00", b"[" * 100_000])
def test_damaged_accounts_do_not_block_the_start(folders, content):
    new, old = folders
    (old / "config.json").write_bytes(content)
    assert take_over(new, old) == FAILED and not new.exists()
    assert (old / "config.json").read_bytes() == content
    assert Vault(new).accounts() == []


def test_a_folder_in_place_of_the_file_does_not_block_the_start(folders):
    new, old = folders
    (old / "config.json").mkdir()
    assert take_over(new, old) == FAILED


def test_damaged_history_is_left_out(folders):
    new, old = folders
    fill(old)
    (old / "quota_history.json").write_text("{bozuk", "utf-8")
    assert "2 hesabınız ve ayarlarınız buraya" in take_over(new, old)
    assert os.listdir(new) == ["config.json"]


def refuse_rename(monkeypatch, times):
    real, calls = os.rename, []

    def rename(*args):
        calls.append(args)
        if len(calls) <= times:
            raise PermissionError
        real(*args)

    monkeypatch.setattr("pulse.store.takeover.os.rename", rename)
    monkeypatch.setattr("pulse.store.takeover.time.sleep", lambda _: None)


def test_a_briefly_locked_copy_is_retried(folders, monkeypatch):
    new, old = folders
    fill(old)
    refuse_rename(monkeypatch, 2)
    assert "2 hesabınız" in take_over(new, old)
    assert sorted(os.listdir(new.parent)) == ["GSBPulse", "GSBPulseHardened"]


@pytest.mark.parametrize("settings_saved", [False, True])
def test_a_failed_copy_is_tried_again_at_the_next_start(folders, monkeypatch, settings_saved):
    new, old = folders
    fill(old)
    refuse_rename(monkeypatch, 5)
    assert take_over(new, old) == FAILED and not new.exists()
    assert list(new.with_name("GSBPulseHardened.yeni").iterdir()) == []  # no copies left lying around
    (new / "logs").mkdir(parents=True)  # what the app creates next
    if settings_saved:
        Vault(new).update_settings({"theme": "kagit"})
    assert "2 hesabınız" in take_over(new, old)
    assert len(Vault(new).accounts()) == 2 and Vault(new).quota_history("a1")
    assert sorted(os.listdir(new.parent)) == ["GSBPulse", "GSBPulseHardened"]


def test_a_retry_never_overwrites_own_accounts(folders, monkeypatch):
    new, old = folders
    fill(old)
    refuse_rename(monkeypatch, 5)
    assert take_over(new, old) == FAILED
    Vault(new).add_account("Benim", TCS[0], "yeni-sifre")
    before = (new / "config.json").read_bytes()
    assert take_over(new, old) == "" and (new / "config.json").read_bytes() == before
    assert sorted(os.listdir(new.parent)) == ["GSBPulse", "GSBPulseHardened"]


@pytest.mark.parametrize("name", ["config.json", "quota_history.json"])
def test_a_file_over_the_size_limit_counts_as_damaged(folders, name):
    new, old = folders
    fill(old)
    with (old / name).open("ab") as handle:
        handle.write(b" " * (5 * 1024 * 1024))  # still valid JSON
    message = take_over(new, old)
    if name == "config.json":
        assert message == FAILED and not new.exists()
    else:
        assert os.listdir(new) == ["config.json"]


@pytest.mark.parametrize("prepare", [lambda old: old.rmdir(), lambda old: (old / "logs").mkdir()])
def test_nothing_to_take_over_says_nothing(folders, prepare):
    new, old = folders
    prepare(old)
    assert take_over(new, old) == "" and not new.exists()


def test_no_dns_state_is_taken_over(folders):
    """This app restores only DNS changes it made itself."""
    new, old = folders
    fill(old)
    (old / "dns.json").write_text(json.dumps({"x": ["9.9.9.9"]}), "utf-8")
    assert take_over(new, old) and not (new / "dns.json").exists()
