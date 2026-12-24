"""Copying the data of the original GSB Pulse on the first start."""

import json
import os

import pytest

from pulse.store.takeover import FAILED, take_over
from pulse.store.vault import Dpapi, Vault
from pulse.system.dns import Dns
from tests.system.test_dns import WIFI, FakeSystem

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


def test_a_failed_copy_leaves_nothing_behind(folders, monkeypatch):
    new, old = folders
    fill(old)

    def refuse(*_):
        raise PermissionError

    monkeypatch.setattr("pulse.store.takeover.os.rename", refuse)
    assert take_over(new, old) == FAILED
    assert os.listdir(new.parent) == ["GSBPulse"]


@pytest.mark.parametrize("prepare", [lambda old: old.rmdir(), lambda old: (old / "logs").mkdir()])
def test_nothing_to_take_over_says_nothing(folders, prepare):
    new, old = folders
    prepare(old)
    assert take_over(new, old) == "" and not new.exists()


def test_the_saved_dns_state_stays_with_the_app_that_made_the_change(folders):
    """Each app restores only what it changed itself.

    With a copy, both would hold "put 9.9.9.9 back": the user restores it here, later picks something else, and
    the uninstaller of the other app or ours would undo that choice. So `dns.json` stays in the old folder.
    """
    new, old = folders
    fill(old)
    (old / "dns.json").write_text(json.dumps({WIFI: ["9.9.9.9"]}), "utf-8")
    system = FakeSystem({WIFI: "1.1.1.1,1.0.0.1"})  # set by the original app
    assert take_over(new, old) and not (new / "dns.json").exists()

    ours = Dns(new / "dns.json", lambda: WIFI, system, sleep=lambda _: None)
    assert ours.restore_all()["ok"] and system.commands == []  # our uninstaller has nothing to undo

    theirs = Dns(old / "dns.json", lambda: WIFI, system, sleep=lambda _: None)
    assert theirs.restore_all()["ok"] and system.static[WIFI] == "9.9.9.9" and len(system.commands) == 1
    assert ours.restore_all()["ok"] and theirs.restore_all()["ok"] and len(system.commands) == 1
