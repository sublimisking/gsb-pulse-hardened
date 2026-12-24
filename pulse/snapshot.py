"""Observed facts and the UI snapshot built from them."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pulse.portal.parsing import PortalStatus
from pulse.system.dns import DNS_PRESETS
from pulse.system.wifi import LOCATION_DENIED, LOCATION_HINT, is_gsb_ssid
from pulse.version import __version__


def _wifi() -> dict[str, Any]:
    return {
        "connected": False, "ssid": "", "bssid": "", "signal": 0, "band": "",
        "rx_mbps": 0.0, "tx_mbps": 0.0, "adapter": "", "state": "disconnected",
    }


def _internet() -> dict[str, Any]:
    return {"online": False, "captive_portal": False, "latency_ms": None, "redirect_url": None}


def _warp() -> dict[str, Any]:
    return {"installed": False, "state": "unknown", "connected": False, "label": "—"}


def _dns() -> dict[str, Any]:
    return {
        "interface": "Wi-Fi", "mode": "unknown", "servers": [], "preset_id": "dhcp", "custom_dns_on": False,
        "using_public_dns": False, "presets": DNS_PRESETS, "system_gsb_ip": "",
    }


@dataclass(frozen=True)
class Facts:
    """Replaced as a whole, never changed in place."""

    wifi: dict[str, Any] = field(default_factory=_wifi)
    internet: dict[str, Any] = field(default_factory=_internet)
    portal: PortalStatus = field(default_factory=lambda: PortalStatus(False, False))
    warp: dict[str, Any] = field(default_factory=_warp)
    dns: dict[str, Any] = field(default_factory=_dns)


def overall_status(facts: Facts, busy: bool) -> str:
    online, captive = facts.internet["online"], facts.internet["captive_portal"]
    if busy:
        return "connecting"
    if facts.portal.authenticated and online:
        return "connected"
    if is_gsb_ssid(facts.wifi["ssid"]) and online and not captive:
        return "connected_no_portal"
    if facts.portal.authenticated:
        return "authenticated_limited"
    if captive or facts.portal.reachable:
        return "portal_login_needed"
    return "online_non_gsb" if online else "offline"


def portal_hints(facts: Facts, overall: str) -> list[str]:
    if overall == "connected":
        return []
    wifi, dns, reachable = facts.wifi, facts.dns, facts.portal.reachable
    primary = facts.portal.primary_package()
    hints = []

    if wifi["state"] == LOCATION_DENIED:
        hints.append(LOCATION_HINT)
    elif not wifi["connected"] and not facts.internet["online"]:
        hints.append("Bilgisayar bir Wi-Fi ağına bağlı görünmüyor. Saatin yanındaki Wi-Fi simgesinden yurdun ağını seçin.")
    elif wifi["ssid"] and not is_gsb_ssid(wifi["ssid"]) and not reachable:
        hints.append(f"Şu an '{wifi['ssid']}' ağındasınız. Bu ağ yurdun Wi-Fi'si değilse giriş sayfası açılmaz.")

    if dns["custom_dns_on"] and not reachable:
        hints.append("Özel DNS açık, bu yüzden giriş sayfası bulunamıyor olabilir.")
    elif wifi["connected"] and not dns["system_gsb_ip"] and not reachable:
        hints.append("Giriş sayfasının adresi şu an bulunamıyor. Kotanız en son okunan değerle gösterilir.")

    if facts.warp["connected"] and not reachable:
        hints.append("Cloudflare WARP açık. Giriş sayfasına ulaşmayı engelleyebilir.")

    if overall == "authenticated_limited":
        if primary and primary.remaining_mb <= 0:
            hints.append("Oturumunuz açık ama genel kotanız bitmiş. İnternet bu yüzden çalışmıyor olabilir; kota yenilenene kadar yeniden bağlanmak işe yaramaz.")
        else:
            hints.append("Oturumunuz açık ama internet yavaş yanıt veriyor. Bir dakika bekleyin, düzelmezse yeniden bağlanın.")
    if overall == "portal_login_needed":
        hints.append("Oturumunuz kapalı. Bağlan'a basın.")
    return hints[:4]


def quota_insights(facts: Facts, today: list[dict[str, Any]], threshold_gb: float) -> dict[str, Any]:
    primary = facts.portal.primary_package()
    used = today[0]["remaining_mb"] - today[-1]["remaining_mb"] if len(today) >= 2 else -1.0
    return {
        "low_warning": bool(primary) and primary.remaining_mb / 1024.0 <= threshold_gb,
        "low_threshold_gb": threshold_gb,
        "today_used_mb": round(used, 1) if used >= 0 else None,
    }


def build(
    facts: Facts, *, now: float, busy: bool, busy_message: str, settings: dict[str, Any], accounts: list[dict[str, Any]],
    active_account_id: str | None, history: list[dict[str, Any]], today: list[dict[str, Any]],
    bandwidth: dict[str, Any], pending_kick: dict[str, Any] | None, pause_message: str,
    notice: str, other_app_running: bool, legacy_configs: list[dict[str, str]], auto_logout_at: float | None, autopilot: dict[str, Any],
) -> dict[str, Any]:
    overall = overall_status(facts, busy)
    portal = facts.portal.to_dict()
    elapsed = max(0, int(now - facts.portal.fetched_at))
    portal["live_session_seconds"] = facts.portal.session_seconds + elapsed if facts.portal.authenticated else 0
    return {
        "contract_version": "2.0",
        "overall_status": overall,
        "busy": busy,
        "busy_message": busy_message,
        "wifi": dict(facts.wifi),
        "internet": dict(facts.internet),
        "portal": portal,
        "portal_hints": portal_hints(facts, overall),
        "dns_blocks_quota": overall != "connected" and not facts.portal.reachable and facts.dns["custom_dns_on"],
        "quota_insights": quota_insights(facts, today, settings["low_quota_warn_gb"]),
        "warp": dict(facts.warp),
        "dns": dict(facts.dns),
        "bandwidth": dict(bandwidth),
        "settings": settings,
        "accounts": accounts,
        "active_account_id": active_account_id,
        "pending_kick": pending_kick,
        "yielded_to_other_device": bool(pause_message),
        "yield_message": pause_message,
        "app_version": __version__,
        "quota_history": history,
        "notice": notice,
        "other_app_running": other_app_running,
        "legacy_configs": [] if accounts else [dict(item) for item in legacy_configs],
        "auto_logout_at": auto_logout_at,
        "autopilot": autopilot,
    }
