"""One table for every setting: default, type, range or allowed values."""

from __future__ import annotations

import ipaddress
import math
import re
from typing import Any, NamedTuple


class Setting(NamedTuple):
    default: Any
    kind: str  # bool | int | float | choice | ssid | mac | ipv4
    low: float | None = None
    high: float | None = None
    choices: tuple[str, ...] = ()


def _flag(default: bool) -> Setting:
    return Setting(default, "bool")


def _choice(default: str, *others: str) -> Setting:
    return Setting(default, "choice", choices=(default, *others))


TABLE: dict[str, Setting] = {
    "other_device_policy": _choice("ask", "auto", "never"),
    "auto_pilot": _flag(True),
    "auto_switch_wifi": _flag(False),
    "target_ssid": Setting("GSBWIFI", "ssid"),
    "preferred_bssid": Setting("", "mac"),
    "auto_warp": _flag(False),
    "pause_warp_for_login": _flag(True),
    "minimize_to_tray": _flag(True),
    "start_with_windows": _flag(False),
    "start_minimized": _flag(False),
    "check_interval_sec": Setting(20, "int", 5, 300),
    "quota_poll_sec": Setting(300, "int", 60, 3600),
    "aggressive_retries": Setting(6, "int", 1, 20),
    "peak_hour_mode": _flag(True),
    "last_custom_dns_preset": _choice("cloudflare", "google", "quad9", "adguard", "opendns", "custom"),
    "custom_dns_primary": Setting("", "ipv4"),
    "custom_dns_secondary": Setting("", "ipv4"),
    "theme": _choice("komuta", "kagit", "terminal", "gece"),
    "ui_mode": _choice("advanced", "simple"),  # a new data directory starts with "simple" (vault)
    "tutorial_done": _flag(False),
    "low_quota_warn_gb": Setting(2.0, "float", 0.5, 20.0),
    "tls_chain_fallback": _flag(True),
    "notifications": _flag(True),
}

_OLD_THEMES = {"dark": "komuta", "system": "komuta", "light": "kagit"}
_INVALID = object()


def defaults() -> dict[str, Any]:
    return {key: setting.default for key, setting in TABLE.items()}


def _coerce(setting: Setting, value: Any) -> Any:
    kind = setting.kind
    if kind == "bool":
        return value if isinstance(value, bool) else _INVALID
    if kind in ("int", "float"):
        if isinstance(value, bool):
            return _INVALID
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return _INVALID
        if not math.isfinite(number):
            return _INVALID
        number = min(max(number, setting.low), setting.high)
        return int(number) if kind == "int" else number
    if not isinstance(value, str):
        return _INVALID
    if kind == "choice":
        return value if value in setting.choices else _INVALID
    if kind == "ssid":
        return value if value.strip() and len(value.encode("utf-8", "replace")) <= 32 else _INVALID
    if value == "":
        return value
    if kind == "mac":
        return value if re.fullmatch(r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}", value) else _INVALID
    try:
        return str(ipaddress.IPv4Address(value.strip()))
    except ValueError:
        return _INVALID


def apply(current: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Unknown keys and unusable values are ignored; numbers are clamped."""
    result = dict(current)
    for key, value in patch.items():
        if key in TABLE:
            clean = _coerce(TABLE[key], value)
            if clean is not _INVALID:
                result[key] = clean
    return result


def load(stored: dict[str, Any]) -> dict[str, Any]:
    """Stored values over defaults, old values migrated.

    Unknown keys are dropped; `tls_chain_fallback` only ever means a verified fallback.
    """
    values = dict(stored)
    theme = values.get("theme")
    if isinstance(theme, str):
        values["theme"] = _OLD_THEMES.get(theme, theme)
    return apply(defaults(), values)
