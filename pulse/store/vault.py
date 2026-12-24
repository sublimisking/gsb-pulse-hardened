"""Accounts (DPAPI), config.json, quota_history.json and the legacy config.ini import.

Reads the file formats of the original GSB Pulse too, which pulse/store/takeover.py copies here.
"""

from __future__ import annotations

import base64
import configparser
import ctypes
import json
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pulse.store import settings as settings_table
from pulse.store.log import Redactor
from pulse.system import paths

FORMAT_VERSION = 3
HISTORY_LIMIT = 500


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


class Dpapi:
    """Windows DPAPI, current-user scope."""

    _UI_FORBIDDEN = 0x01

    def _call(self, function: str, data: bytes, description: str | None) -> bytes:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
        kernel32.LocalFree.restype = wintypes.HLOCAL
        method = getattr(crypt32, function)
        method.restype = wintypes.BOOL
        method.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                           ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
        buffer = ctypes.create_string_buffer(data, len(data))
        source = _Blob(len(data), buffer)
        result = _Blob()
        text = ctypes.c_wchar_p(description) if description else None
        if not method(ctypes.byref(source), text, None, None, None, self._UI_FORBIDDEN, ctypes.byref(result)):
            raise OSError(f"DPAPI {function} failed (winerr={ctypes.get_last_error()})")
        try:
            return ctypes.string_at(result.pbData, result.cbData)
        finally:
            kernel32.LocalFree(result.pbData)

    def protect(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        blob = self._call("CryptProtectData", plaintext.encode("utf-8"), "GSBPulseHardened")
        return base64.b64encode(blob).decode("ascii")

    def unprotect(self, token: str) -> str:
        if not token:
            return ""
        return self._call("CryptUnprotectData", base64.b64decode(token), None).decode("utf-8")


class DecryptError(Exception):
    """A stored secret cannot be read any more; the message is for the user."""

    code = "decrypt_failed"

    def __init__(self, account_id: str) -> None:
        super().__init__("Kayıtlı bilgiler okunamıyor. Hesabı düzenleyip kimlik numaranızı ve şifrenizi yeniden yazın.")
        self.account_id = account_id


@dataclass(frozen=True, repr=False)
class Credentials:
    account_id: str
    tc: str
    password: str
    verified: bool = False  # the portal has accepted this TC and password before

    def __repr__(self) -> str:
        return f"Credentials(account_id={self.account_id!r}, tc='***', password='***')"


def mask_tc(tc: str) -> str:
    tc = (tc or "").strip()
    if len(tc) <= 4:
        return "*" * len(tc)
    return f"{tc[:3]}{'*' * (len(tc) - 5)}{tc[-2:]}"


def _number(value: Any) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _midnight(now: float) -> int:
    day = time.localtime(now)
    return int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1)))


def valid_config(raw: Any) -> bool:
    if not isinstance(raw, dict):
        return False
    return isinstance(raw.get("accounts", []), list) and isinstance(raw.get("settings", {}), dict)


def valid_account(a: Any) -> bool:
    return isinstance(a, dict) and all(isinstance(a.get(k), str) for k in ("id", "tc_enc", "pw_enc")) and bool(a["id"])


class Vault:
    """Thread-safe store. `notices` holds messages the user has to see."""

    def __init__(
        self,
        data_dir: Path | None = None,
        protector: Any = None,
        redactor: Redactor | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir else paths.data_dir()
        self.config_path = self.data_dir / "config.json"
        self.history_path = self.data_dir / "quota_history.json"
        self.backup_path = self.data_dir / "config.v2.bak.json"
        self.notices: list[str] = []
        self._protector = protector or Dpapi()
        self._redactor = redactor or Redactor()
        self._clock = clock
        self._lock = threading.RLock()
        self._needs_backup = False
        self._rejected = False
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._data = self._load_config()
        if self._rejected:
            self._save_config()
        self._history = self._load_history()

    # Files

    def _read_json(self, path: Path, valid: Callable[[Any], bool]) -> Any:
        """None when missing or damaged; a damaged file is kept aside."""
        for attempt in range(10):
            try:
                content = path.read_bytes()
                break
            except FileNotFoundError:
                return None
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05)
        try:
            raw = json.loads(content.decode("utf-8-sig"))
            if valid(raw):
                return raw
        except (ValueError, RecursionError):
            pass
        kept = self._aside(path)
        os.replace(path, kept)
        self.notices.append(f"{path.name} dosyası bozuktu; {kept.name} adıyla saklandı ve temiz bir dosyayla başlandı.")
        return None

    def _aside(self, path: Path) -> Path:
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self._clock()))
        kept = path.with_name(f"{path.stem}.bozuk-{stamp}.json")
        number = 1
        while kept.exists():
            number += 1
            kept = path.with_name(f"{path.stem}.bozuk-{stamp}-{number}.json")
        return kept

    def _write_json(self, path: Path, value: Any) -> None:
        temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(value, handle, indent=2, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            for attempt in range(10):
                try:
                    os.replace(temp, path)
                    return
                except PermissionError:
                    if attempt == 9:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        finally:
            temp.unlink(missing_ok=True)

    def _load_config(self) -> dict[str, Any]:
        is_new = not any(self.data_dir.glob("config*.json"))  # a damaged or backed-up one is an existing install
        raw = self._read_json(self.config_path, valid_config)
        if raw is None:
            raw = {"version": FORMAT_VERSION, "settings": {"ui_mode": "simple"} if is_new else {}}
        version = raw.get("version")
        self._needs_backup = not isinstance(version, int) or version < FORMAT_VERSION
        entries = raw.get("accounts", [])
        accounts = [a for a in entries if valid_account(a)]
        if len(accounts) < len(entries):  # keep the bad ones aside, show the rest
            kept = self._aside(self.data_dir / "accounts.json")
            self._write_json(kept, [a for a in entries if not valid_account(a)])
            self.notices.append(f"Bozuk hesap kaydı {kept.name} dosyasında saklandı; diğer hesaplar korundu.")
            self._rejected = True
        for account in accounts:
            # Only accounts from earlier versions lack the key; a successful sync proves their password.
            account.setdefault("pw_verified", bool(account.get("last_sync") or account.get("last_owner_name")))
            self._redactor.add(*(v for v in (account.get("label"), account.get("last_owner_name")) if isinstance(v, str)))
        return {
            "version": FORMAT_VERSION,
            "active_account_id": raw.get("active_account_id"),
            "accounts": accounts,
            "settings": settings_table.load(raw.get("settings", {})),
        }

    def _save_config(self) -> None:
        if self._needs_backup:
            if self.config_path.exists() and not self.backup_path.exists():
                shutil.copy2(self.config_path, self.backup_path)
            self._needs_backup = False
        self._write_json(self.config_path, self._data)

    def _load_history(self) -> list[dict[str, Any]]:
        raw = self._read_json(self.history_path, lambda value: isinstance(value, list)) or []
        ids = {a["id"] for a in self._data["accounts"]}
        by_name: dict[str, list[str]] = {}
        for account in self._data["accounts"]:
            by_name.setdefault(str(account.get("last_owner_name") or ""), []).append(account["id"])
        history, migrated = [], False
        for item in raw:
            if not isinstance(item, dict) or _number(item.get("remaining_mb")) is None or _number(item.get("ts")) is None:
                continue
            if "owner" in item:  # format 2 has the holder's name instead of the account id
                migrated = True
                item = dict(item)
                owner = str(item.pop("owner") or "")
                matches = by_name.get(owner, []) if owner else []
                item["account_id"] = owner if owner in ids else matches[0] if len(matches) == 1 else None
            history.append(item)
        if migrated:
            self._write_json(self.history_path, self._trim(history))
        return self._trim(history)

    def _trim(self, history: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The newest entries up to the limit, but never drop one from today."""
        cut, today = len(history) - HISTORY_LIMIT, _midnight(self._clock())
        return [h for i, h in enumerate(history) if i >= cut or h.get("ts", 0) >= today]

    # Settings

    def settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data["settings"])

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data["settings"] = settings_table.apply(self._data["settings"], patch)
            self._save_config()
            return dict(self._data["settings"])

    # Accounts

    def _find(self, account_id: str | None) -> dict[str, Any] | None:
        return next((a for a in self._data["accounts"] if a["id"] == account_id), None)

    def _decrypt(self, account: dict[str, Any], key: str) -> str:
        try:
            value = self._protector.unprotect(account[key])
        except (OSError, ValueError) as error:
            raise DecryptError(account["id"]) from error
        self._redactor.add(value)
        return value

    def _view(self, account: dict[str, Any]) -> dict[str, Any]:
        try:
            tc = self._decrypt(account, "tc_enc")
        except DecryptError:
            tc = ""
        owner = account.get("last_owner_name")
        label = account.get("label")
        return {
            "id": account["id"],
            "label": label if isinstance(label, str) and label else "GSB Hesabı",
            "tc_masked": mask_tc(tc),
            "is_active": account["id"] == self.active_account_id(),
            "last_owner_name": owner if isinstance(owner, str) else "",
            "last_remaining_mb": _number(account.get("last_remaining_mb")),
            "last_total_mb": _number(account.get("last_total_mb")),
            "last_sync": _number(account.get("last_sync")),
        }

    def accounts(self) -> list[dict[str, Any]]:
        """Views for the UI: masked TC, never a password."""
        with self._lock:
            return [self._view(a) for a in self._data["accounts"]]

    def active_account_id(self) -> str | None:
        with self._lock:
            wanted = self._data["active_account_id"]
            if self._find(wanted):
                return wanted
            return self._data["accounts"][0]["id"] if self._data["accounts"] else None

    def credentials(self, account_id: str | None = None) -> Credentials | None:
        """Raises DecryptError."""
        with self._lock:
            account = self._find(account_id or self.active_account_id())
            if not account:
                return None
            return Credentials(
                account["id"], self._decrypt(account, "tc_enc"), self._decrypt(account, "pw_enc"),
                account.get("pw_verified") is True,
            )

    def mark_password_verified(self, used: Credentials) -> None:
        """The portal accepted these; ignored if the account was edited meanwhile."""
        with self._lock:
            account = self._find(used.account_id)
            try:
                if not account or (used.tc, used.password) != (
                    self._decrypt(account, "tc_enc"), self._decrypt(account, "pw_enc")
                ):
                    return
            except DecryptError:
                return
            account["pw_verified"], account["last_accepted"] = True, int(self._clock())
            self._save_config()

    def last_success(self, account_id: str) -> float:
        """When the portal last accepted the password or showed this account's quota; 0 if never."""
        with self._lock:
            account = self._find(account_id) or {}
            return max(_number(account.get(key)) or 0 for key in ("last_accepted", "last_sync"))

    def _set_secret(self, account: dict[str, Any], key: str, value: str) -> None:
        """A changed TC or password has to be verified again."""
        try:
            unchanged = self._decrypt(account, key) == value
        except DecryptError:
            unchanged = False
        if not unchanged:
            account["pw_verified"] = False
        account[key] = self._protector.protect(value)

    def add_account(self, label: str, tc: str, password: str, make_active: bool = True) -> dict[str, Any]:
        """The same TC updates the existing account. The password is kept as typed."""
        tc = (tc or "").strip()
        if not tc or not password:
            raise ValueError("Kimlik numarası ve şifre boş olamaz.")
        with self._lock:
            label = (label or "").strip() or f"Hesap {len(self._data['accounts']) + 1}"
            self._redactor.add(label, tc, password)
            account = None
            for existing in self._data["accounts"]:
                try:
                    if self._decrypt(existing, "tc_enc") == tc:
                        account = existing
                        break
                except DecryptError:
                    pass
            if account:
                account["label"] = label
                self._set_secret(account, "pw_enc", password)
            else:
                account = {
                    "id": uuid.uuid4().hex[:10],
                    "label": label,
                    "tc_enc": self._protector.protect(tc),
                    "pw_enc": self._protector.protect(password),
                    "pw_verified": False,
                    "created_at": int(self._clock()),
                    "last_owner_name": "",
                    "last_remaining_mb": None,
                    "last_total_mb": None,
                    "last_sync": None,
                }
                self._data["accounts"].append(account)
            if make_active or not self._find(self._data["active_account_id"]):
                self._data["active_account_id"] = account["id"]
            self._save_config()
            return self._view(account)

    def update_account(
        self, account_id: str, label: str | None = None, tc: str | None = None, password: str | None = None
    ) -> bool:
        """Empty values mean unchanged."""
        with self._lock:
            account = self._find(account_id)
            if not account:
                return False
            if label and label.strip():
                account["label"] = label.strip()
                self._redactor.add(account["label"])
            if tc and tc.strip():
                self._redactor.add(tc.strip())
                self._set_secret(account, "tc_enc", tc.strip())
            if password:
                self._redactor.add(password)
                self._set_secret(account, "pw_enc", password)
            self._save_config()
            return True

    def delete_account(self, account_id: str) -> bool:
        with self._lock:
            account = self._find(account_id)
            if not account:
                return False
            # The upgrade backup holds the same secrets, so it goes too (and is not made again).
            self.backup_path.unlink(missing_ok=True)
            self._needs_backup = False
            before = {**self._data, "accounts": list(self._data["accounts"])}
            self._data["accounts"].remove(account)
            if self._data["active_account_id"] == account_id:
                self._data["active_account_id"] = None
                self._data["active_account_id"] = self.active_account_id()
            try:
                self._save_config()
            except OSError:
                self._data = before  # still on disk, so still shown
                raise
            return True

    def set_active_account(self, account_id: str) -> bool:
        with self._lock:
            if not self._find(account_id):
                return False
            self._data["active_account_id"] = account_id
            self._save_config()
            return True

    def cache_account_info(
        self,
        account_id: str,
        owner_name: str | None = None,
        remaining_mb: float | None = None,
        total_mb: float | None = None,
    ) -> None:
        """Only for a session known to belong to this account; no fallback to the active one."""
        with self._lock:
            account = self._find(account_id)
            if not account or not (owner_name or remaining_mb is not None or total_mb is not None):
                return
            if owner_name:
                self._redactor.add(owner_name)
                account["last_owner_name"] = owner_name
            if remaining_mb is not None:
                account["last_remaining_mb"] = round(remaining_mb, 2)
                account["last_sync"] = int(self._clock())
            if total_mb is not None:
                account["last_total_mb"] = round(total_mb, 2)
            self._save_config()

    # Quota history

    def record_quota(
        self, account_id: str, total_mb: float, remaining_mb: float, social_remaining_mb: float | None = None
    ) -> None:
        with self._lock:
            now = int(self._clock())
            last = next((h for h in reversed(self._history) if h.get("account_id") == account_id), None)
            if last and abs(last["remaining_mb"] - remaining_mb) < 0.05 and now - last.get("ts", 0) < 240:
                return
            self._history.append({
                "ts": now,
                "account_id": account_id,
                "total_mb": round(total_mb, 2),
                "remaining_mb": round(remaining_mb, 2),
                "social_remaining_mb": None if social_remaining_mb is None else round(social_remaining_mb, 2),
            })
            self._history = self._trim(self._history)
            self._write_json(self.history_path, self._history)

    def quota_history(self, account_id: str | None = None, limit: int = 48) -> list[dict[str, Any]]:
        with self._lock:
            items = [h for h in self._history if not account_id or h.get("account_id") == account_id]
            return [dict(h) for h in items[-limit:]]

    def todays_quota_history(self, account_id: str) -> list[dict[str, Any]]:
        """Every entry of one account since local midnight."""
        with self._lock:
            today = _midnight(self._clock())
            return [dict(h) for h in self._history if h.get("account_id") == account_id and h.get("ts", 0) >= today]

    # Legacy config.ini. Nothing is scanned unless one of these is called.

    def find_legacy_configs(self, home: Path | None = None) -> list[dict[str, str]]:
        return [
            {"suggested_label": f"Eski Hesap #{n}", "path": str(path), "tc_masked": mask_tc(tc)}
            for n, (path, tc, _) in enumerate(_scan_legacy(home or Path.home()), 1)
        ]

    def import_legacy_configs(self, home: Path | None = None) -> list[dict[str, Any]]:
        """Each result has `source_path`: that plaintext file still exists afterwards.

        A file that cannot be imported is skipped and noted in `notices`; nothing is raised.
        """
        imported = []
        for index, (path, tc, password) in enumerate(_scan_legacy(home or Path.home())):
            try:
                view = self.add_account(f"Hesap {index + 1}", tc, password, make_active=index == 0)
            except (OSError, ValueError):
                self.notices.append(f"Eski hesap dosyası alınamadı: {path}")
                continue
            imported.append({**view, "source_path": str(path)})
        return imported


def _parse_legacy_ini(path: Path) -> tuple[str, str]:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8-sig")
        tc = parser["Credentials"].get("TC_KIMLIK", "").strip()
        password = parser["Credentials"].get("SIFRE", "").strip()
    except (OSError, ValueError, KeyError, configparser.Error):
        return "", ""
    if tc in ("", "BURAYA_TC_YAZIN") or password in ("", "BURAYA_SIFRE_YAZIN"):
        return "", ""
    return tc, password


def _scan_legacy(home: Path) -> list[tuple[Path, str, str]]:
    """Up to 3 levels below the usual user folders, one entry per TC."""
    found: list[tuple[Path, str, str]] = []
    seen_paths: set[str] = set()
    seen_tcs: set[str] = set()

    def scan(base: Path, depth: int) -> None:
        try:
            # os.path.isdir / isfile never raise, unlike Path on an access-denied entry
            entries = [e for e in base.iterdir() if os.path.isdir(e)]
        except OSError:
            return
        for entry in entries:
            name = entry.name.lower()
            if "gsbwifi" not in name and name not in ("gsb", "dist"):
                continue
            for candidate in (entry / "config.ini", entry / "dist" / "config.ini"):
                key = str(candidate).lower()
                if key in seen_paths or not os.path.isfile(candidate):
                    continue
                seen_paths.add(key)
                tc, password = _parse_legacy_ini(candidate)
                if tc and password and tc not in seen_tcs:
                    seen_tcs.add(tc)
                    found.append((candidate, tc, password))
            if depth < 3:
                scan(entry, depth + 1)

    for folder in (home / "Desktop", home / "OneDrive" / "Desktop", home / "Downloads", home / "Documents"):
        scan(folder, 0)
    return found
