import json
import os
import threading
import time
import tomllib
from pathlib import Path

import pytest

from pulse.store import vault as vault_module
from pulse.store.log import Redactor
from pulse.store.vault import DecryptError, Dpapi, Vault, mask_tc
from pulse.system import paths
from pulse.version import __version__

TC = "12345678901"


class FakeProtector:
    broken = False

    def protect(self, text):
        return "enc:" + text[::-1]

    def unprotect(self, token):
        if self.broken or not token.startswith("enc:"):
            raise OSError("cannot decrypt")
        return token[4:][::-1]


def make(directory, **kw):
    kw.setdefault("protector", FakeProtector())
    return Vault(directory, **kw)


def old_config(directory, **settings):
    directory.mkdir(parents=True, exist_ok=True)
    data = {
        "version": 1,
        "active_account_id": "abc",
        "accounts": [{"id": "abc", "label": "Ben", "tc_enc": "enc:" + TC[::-1], "pw_enc": "enc:wp",
                      "last_owner_name": "AYŞE YILMAZ"}],
        "settings": settings,
    }
    (directory / "config.json").write_text(json.dumps(data), encoding="utf-8")
    return (directory / "config.json").read_bytes()


def test_views_have_no_plaintext_and_credentials_are_masked(tmp_path):
    vault = make(tmp_path)
    view = vault.add_account("Ben", f" {TC} ", "  s3cret pw  ")
    creds = vault.credentials()
    assert (creds.tc, creds.password) == (TC, "  s3cret pw  "), "password not stripped"
    text = json.dumps(vault.accounts()) + repr(creds) + str(creds) + f"{creds}"
    assert TC not in text and "s3cret" not in text
    assert view["tc_masked"] == mask_tc(TC) == "123******01"
    stored = vault.config_path.read_text(encoding="utf-8")
    assert TC not in stored and "s3cret" not in stored


def test_account_operations(tmp_path):
    vault = make(tmp_path)
    first = vault.add_account("A", TC, "one")["id"]
    second = vault.add_account("", "22222222222", "two")["id"]
    assert vault.add_account("A2", TC, "new", make_active=False)["id"] == first
    assert vault.active_account_id() == second and len(vault.accounts()) == 2
    assert vault.update_account(first, label="", tc="", password="")
    assert vault.credentials(first).password == "new"
    assert vault.set_active_account(first) and vault.delete_account(first)
    assert vault.active_account_id() == second
    assert not vault.delete_account("yok") and not vault.set_active_account("yok")
    assert make(tmp_path).accounts()[0]["label"] == "Hesap 2"


def test_b02_concurrent_saves_from_threads(tmp_path):
    vault = make(tmp_path)
    account = vault.add_account("A", TC, "pw")["id"]
    errors = []

    def work(n):
        try:
            for i in range(15):
                vault.update_settings({"aggressive_retries": n + 1})
                vault.cache_account_info(account, remaining_mb=i)
                vault.record_quota(account, 1000, n * 100 + i)
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert len(json.loads(vault.history_path.read_text(encoding="utf-8"))) == 90
    assert make(tmp_path).accounts()[0]["id"] == account
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("failures, saved", [(3, True), (100, False)])
def test_b02_sharing_violation_on_replace(tmp_path, monkeypatch, failures, saved):
    vault = make(tmp_path)
    vault.update_settings({"theme": "gece"})
    real, calls = os.replace, []

    def flaky(source, target):
        calls.append(source)
        if len(calls) <= failures:
            raise PermissionError(13, "in use", str(target))
        real(source, target)

    monkeypatch.setattr(vault_module.os, "replace", flaky)
    monkeypatch.setattr(vault_module.time, "sleep", lambda _: None)
    if saved:
        vault.update_settings({"theme": "kagit"})
    else:
        with pytest.raises(PermissionError):
            vault.update_settings({"theme": "kagit"})
    monkeypatch.undo()
    assert make(tmp_path).settings()["theme"] == ("kagit" if saved else "gece")
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize(
    "content",
    [b"{not json", b"", b"\xff\xfe\x00", b"[1,2]", b'"text"', b"null", b'{"accounts": 5}',
     b'{"settings": []}'],
)
def test_b12_corrupt_or_wrong_shaped_config_is_kept_aside(tmp_path, content):
    (tmp_path / "config.json").write_bytes(content)
    vault = make(tmp_path, clock=lambda: 1_000_000_000)
    assert vault.accounts() == [] and len(vault.notices) == 1
    (kept,) = tmp_path.glob("config.bozuk-*.json")
    assert kept.read_bytes() == content
    vault.add_account("A", TC, "pw")
    assert kept.read_bytes() == content


def test_b12_corrupt_history_is_kept_aside(tmp_path):
    (tmp_path / "quota_history.json").write_text('{"a": 1}', encoding="utf-8")
    vault = make(tmp_path)
    assert vault.quota_history() == [] and vault.notices
    assert list(tmp_path.glob("quota_history.bozuk-*.json"))


def test_f033_old_format_is_migrated_with_backup(tmp_path):
    original = old_config(tmp_path, theme="light", verify_ssl=False, aggressive_retries=500, junk=1)
    history = [{"ts": 1, "owner": "AYŞE YILMAZ", "total_mb": 9, "remaining_mb": 5},
               {"ts": 2, "owner": "abc", "total_mb": 9, "remaining_mb": 4},
               {"ts": 3, "owner": "BAŞKA BİRİ", "total_mb": 9, "remaining_mb": 3}]
    (tmp_path / "quota_history.json").write_text(json.dumps(history), encoding="utf-8")

    vault = make(tmp_path)
    assert [h["account_id"] for h in vault.quota_history()] == ["abc", "abc", None]
    on_disk = vault.history_path.read_text(encoding="utf-8")
    assert "YILMAZ" not in on_disk and "BAŞKA" not in on_disk
    assert vault.config_path.read_bytes() == original and not vault.backup_path.exists()

    settings = vault.settings()
    assert settings["theme"] == "kagit" and settings["aggressive_retries"] == 20
    assert settings["tls_chain_fallback"] is True and "verify_ssl" not in settings and "junk" not in settings
    assert vault.credentials().password == "pw"

    vault.update_settings({"theme": "gece"})
    assert vault.backup_path.read_bytes() == original
    again = make(tmp_path)
    again.update_settings({"theme": "komuta"})
    assert again.backup_path.read_bytes() == original


def test_new_install_makes_no_backup(tmp_path):
    make(tmp_path).add_account("A", TC, "pw")
    make(tmp_path).update_settings({"theme": "gece"})
    assert not (tmp_path / "config.v2.bak.json").exists()


def test_b13_decryption_failure_is_structured(tmp_path):
    old_config(tmp_path)
    protector = FakeProtector()
    protector.broken = True
    vault = make(tmp_path, protector=protector)
    assert vault.accounts()[0]["tc_masked"] == ""
    with pytest.raises(DecryptError) as caught:
        vault.credentials()
    assert caught.value.account_id == "abc" and caught.value.code == "decrypt_failed"
    assert "yeniden yazın" in str(caught.value)


def test_history_dedup_is_per_account_and_capped(tmp_path):
    now = [time.mktime((2026, 12, 24, 12, 0, 0, 0, 0, -1))]
    vault = make(tmp_path, clock=lambda: now[0])
    vault.record_quota("a", 10, 5)
    vault.record_quota("b", 10, 5)
    vault.record_quota("a", 10, 5)
    assert len(vault.quota_history()) == 2
    now[0] += 241
    vault.record_quota("a", 10, 5)
    assert len(vault.quota_history("a")) == 2
    for i in range(510):
        vault.record_quota("a", 1000, i)
    now[0] += 86400  # older entries are trimmed once they are not from today
    vault.record_quota("a", 1000, 9999)
    assert len(vault.quota_history(limit=1000)) == 500


def test_legacy_import_reports_the_plaintext_file(tmp_path):
    home = tmp_path / "home"
    ini = home / "Desktop" / "gsbwifi-bypass" / "config.ini"
    ini.parent.mkdir(parents=True)
    ini.write_text(f"[Credentials]\nTC_KIMLIK={TC}\nSIFRE=a%b\n", encoding="utf-8")
    vault = make(tmp_path / "data")
    assert vault.accounts() == []
    assert vault.find_legacy_configs(home) == [
        {"suggested_label": "Eski Hesap #1", "path": str(ini), "tc_masked": mask_tc(TC)}
    ]
    (imported,) = vault.import_legacy_configs(home)
    assert imported["source_path"] == str(ini) and ini.exists()
    assert vault.credentials().password == "a%b"


def _ini(home, folder, content):
    path = home / "Desktop" / folder / "config.ini"
    path.parent.mkdir(parents=True)
    path.write_bytes(content)


def test_bad_legacy_files_never_raise_and_percent_is_literal(tmp_path):
    home = tmp_path / "home"
    _ini(home, "gsbwifi-1", b"no section header %")
    _ini(home, "gsbwifi-2", b"\xff\xfe\x00 not utf-8")
    _ini(home, "gsbwifi-3", b"[Other]\nx=1\n")
    _ini(home, "gsbwifi-4", f"[Credentials]\nTC_KIMLIK={TC}\nSIFRE=50%(x)s%\n".encode())
    vault = make(tmp_path / "data")
    assert [f["tc_masked"] for f in vault.find_legacy_configs(home)] == [mask_tc(TC)]
    assert len(vault.import_legacy_configs(home)) == 1
    assert vault.credentials().password == "50%(x)s%"


def test_v01_import_failure_is_noted_not_raised(tmp_path):
    home = tmp_path / "home"
    _ini(home, "gsb", f"[Credentials]\nTC_KIMLIK={TC}\nSIFRE=%\n".encode())

    class Failing(FakeProtector):
        def protect(self, text):
            raise OSError("no DPAPI")

    vault = make(tmp_path / "data", protector=Failing())
    assert vault.import_legacy_configs(home) == [] and vault.notices


def test_v02_todays_history_is_complete_and_from_local_midnight(tmp_path):
    noon = time.mktime((2026, 12, 24, 12, 0, 0, 0, 0, -1))
    now = [noon - 13 * 3600]  # 23:00 yesterday
    vault = make(tmp_path, clock=lambda: now[0])
    vault.record_quota("a", 1000, 900)
    now[0] = noon
    for i in range(600):
        vault.record_quota("a", 1000, i)
    vault.record_quota("b", 1000, 1)
    today = vault.todays_quota_history("a")
    assert len(today) == 600 and today[0]["remaining_mb"] == 0
    assert len(make(tmp_path, clock=lambda: now[0]).todays_quota_history("a")) == 600
    assert len(vault.quota_history("a", limit=30)) == 30


def test_secrets_are_registered_for_redaction(tmp_path):
    old_config(tmp_path)
    redactor = Redactor()
    vault = make(tmp_path, redactor=redactor)
    assert "YILMAZ" not in redactor("AYŞE YILMAZ")
    vault.add_account("Yurt Odam", "22222222222", "Parola-9!")
    assert redactor("Yurt Odam Parola-9!") == "<gizli> <gizli>"


def test_dpapi_round_trip():
    token = Dpapi().protect("şifre 123")
    assert token != "şifre 123" and Dpapi().unprotect(token) == "şifre 123"
    assert Dpapi().protect("") == "" == Dpapi().unprotect("")
    with pytest.raises((OSError, ValueError)):
        Dpapi().unprotect("AAAA")


def test_data_dir_and_system_paths(guard):
    assert paths.data_dir() == guard.data_dir == Vault(protector=FakeProtector()).data_dir
    assert paths.system_exe("netsh.exe").is_file() and paths.powershell_exe().is_file()
    assert paths.system_exe("netsh.exe").is_absolute()
    assert paths.warp_cli() is None or paths.warp_cli().is_absolute()


def test_version_has_one_value():
    project = tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == __version__


def test_password_verified_is_persisted_and_reset_on_new_tc_or_password(tmp_path):
    vault = make(tmp_path)
    account = vault.add_account("A", TC, "one")["id"]
    assert vault.credentials().verified is False
    vault.mark_password_verified(vault.credentials())
    assert make(tmp_path).credentials().verified
    vault.update_account(account, label="B", tc=TC, password="one")
    vault.add_account("C", TC, "one")
    assert vault.credentials().verified
    for change in ({"password": "two"}, {"tc": "22222222222"}):
        vault.mark_password_verified(vault.credentials())
        vault.update_account(account, **change)
        assert vault.credentials().verified is False
    vault.mark_password_verified(vault.credentials())
    vault.add_account("A", "22222222222", "three")
    assert make(tmp_path).credentials().verified is False


@pytest.mark.parametrize("change", [{"password": "two"}, {"tc": "22222222222"}])
def test_a_login_with_replaced_secrets_verifies_nothing(tmp_path, change):
    vault = make(tmp_path)
    account = vault.add_account("A", TC, "one")["id"]
    used = vault.credentials()
    vault.update_account(account, **change)
    vault.mark_password_verified(used)
    assert vault.credentials().verified is False and vault.last_success(account) == 0


@pytest.mark.parametrize("proof, verified", [({"last_sync": 5}, True), ({"last_owner_name": "A B"}, True), ({}, False)])
def test_earlier_accounts_with_a_successful_sync_count_as_verified(tmp_path, proof, verified):
    account = {"id": "abc", "label": "Ben", "tc_enc": "enc:" + TC[::-1], "pw_enc": "enc:wp", **proof}
    (tmp_path / "config.json").write_text(json.dumps({"version": 1, "accounts": [account]}), encoding="utf-8")
    assert make(tmp_path).credentials().verified is verified


@pytest.mark.parametrize("bad", [{"id": "a"}, "junk", None, {"id": "", "tc_enc": "x", "pw_enc": "y"}])
def test_n11_one_bad_account_is_kept_aside_and_the_others_stay(tmp_path, bad):
    old_config(tmp_path)
    data = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    data["accounts"].insert(0, bad)
    (tmp_path / "config.json").write_text(json.dumps(data), encoding="utf-8")
    vault = make(tmp_path)
    assert [a["id"] for a in vault.accounts()] == ["abc"] and len(vault.notices) == 1
    (kept,) = tmp_path.glob("accounts.bozuk-*.json")
    assert json.loads(kept.read_text(encoding="utf-8")) == [bad]
    assert make(tmp_path).notices == []


@pytest.mark.parametrize("saved_first", [True, False])
def test_n03_delete_removes_the_upgrade_backup(tmp_path, saved_first):
    old_config(tmp_path)
    vault = make(tmp_path)
    if saved_first:
        vault.update_settings({"theme": "gece"})
        assert vault.backup_path.exists()
    assert vault.delete_account("abc")
    assert not vault.backup_path.exists()
    assert TC[::-1] not in "".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("*.json"))


def test_failed_delete_changes_nothing_in_memory(tmp_path, monkeypatch):
    vault = Vault(tmp_path, FakeProtector())
    account = vault.add_account("Ana", "10000000146", "x")["id"]

    def fail(*args):
        raise PermissionError("locked")

    monkeypatch.setattr(vault, "_write_json", fail)
    with pytest.raises(OSError):
        vault.delete_account(account)
    assert vault.active_account_id() == account and [a["id"] for a in vault.accounts()] == [account]


@pytest.mark.parametrize("content,mode", [(None, "simple"), ('{"accounts": [], "settings": {}}', "advanced"), ("{", "advanced")])
def test_only_a_new_data_directory_starts_in_simple_mode_item8(tmp_path, content, mode):
    if content is not None:
        (tmp_path / "config.json").write_text(content, encoding="utf-8")
    assert make(tmp_path).settings()["ui_mode"] == mode
    vault = make(tmp_path)  # nothing was saved in between
    assert vault.settings()["ui_mode"] == mode and vault.settings()["tutorial_done"] is False
    vault.update_settings({"tutorial_done": True})
    assert make(tmp_path).settings()["tutorial_done"] is True and make(tmp_path).settings()["ui_mode"] == mode
