"""A stand-in for pulse.service.Service with fixed data."""

from __future__ import annotations

import copy
import threading
from pathlib import Path

from host.bridge import SERVICE_METHODS

ACCOUNTS = [
    {"id": "a1", "label": "Ana <b>", "tc_masked": "123******89", "is_active": True, "last_owner_name": "TEST KİŞİ",
     "last_remaining_mb": 20480.0, "last_total_mb": 32768.0, "last_sync": 1},
    {"id": "a2", "label": "Yedek", "tc_masked": "987******21", "is_active": False, "last_owner_name": "",
     "last_remaining_mb": None, "last_total_mb": None, "last_sync": None},
]
DNS = {
    "interface": "Wi-Fi", "mode": "dhcp", "servers": ["10.0.0.1"], "preset_id": "dhcp", "custom_dns_on": False,
    "using_public_dns": False, "system_gsb_ip": "",
    "presets": [
        {"id": "dhcp", "name": "Otomatik", "desc": "Yurt DNS", "primary": "", "secondary": "", "tag": "DHCP"},
        {"id": "cloudflare", "name": "Cloudflare", "desc": "Hızlı", "primary": "1.1.1.1", "secondary": "1.0.0.1",
         "tag": "Hızlı"},
    ],
}
PACKAGE = {
    "package_type": "total", "total_mb": 32768.0, "remaining_mb": 20480.0, "used_mb": 12288.0,
    "percent_remaining": 62.5, "percent_used": 37.5, "start_date": "01.12.2026", "end_date": "31.12.2026",
    "remaining_time": "7 Gün", "remaining_days": 7.0, "daily_budget_mb": 2925.0,
}
SNAPSHOT = {
    "contract_version": "2.0", "overall_status": "connected", "busy": False, "busy_message": "",
    "wifi": {"connected": True, "ssid": "GSBWIFI", "signal": 80, "band": "5 GHz", "rx_mbps": 300.0},
    "internet": {"online": True, "captive_portal": False, "latency_ms": 20},
    "portal": {"authenticated": True, "owner_name": "TEST KİŞİ", "login_time": "24/12/2026 00:23:35",
               "live_session_seconds": 0, "primary": PACKAGE, "social": None, "fetched_at": None},
    "portal_hints": [], "dns_blocks_quota": False,
    "quota_insights": {"low_warning": False, "low_threshold_gb": 2.0, "today_used_mb": 512.0},
    "warp": {"installed": True, "state": "disconnected", "connected": False, "label": "WARP Kapalı"}, "dns": DNS, "bandwidth": None,
    "settings": {"theme": "komuta", "ui_mode": "advanced", "auto_pilot": True, "other_device_policy": "ask",
                 "tutorial_done": True, "tls_chain_fallback": True, "notifications": True, "minimize_to_tray": True,
                 "aggressive_retries": 6, "low_quota_warn_gb": 2.0, "target_ssid": "GSBWIFI"},
    "accounts": ACCOUNTS, "active_account_id": "a1", "pending_kick": None, "yielded_to_other_device": False,
    "yield_message": "", "app_version": "3.2.3", "quota_history": [], "legacy_configs": [], "notice": "", "other_app_running": False,
    "auto_logout_at": None,
    "autopilot": {"intent": "active", "reason": "", "alive": True, "heartbeat_at": 0},
}


class FakeVault:
    def get_account_credentials(self, _account_id=None):
        return "SECRET"


class FakeService:
    def __init__(self, emit, *, data_dir=None):
        self.emit = emit
        self.vault = FakeVault()
        self.data_dir = data_dir
        self.data = copy.deepcopy(SNAPSHOT)
        self.calls: list[tuple] = []
        self.answers: dict[str, object] = {}
        self.visible: list[bool] = []
        self.started = threading.Event()
        self.stopped = threading.Event()

    def snapshot(self):
        return copy.deepcopy(self.data)

    def start(self):
        self.started.set()

    def stop(self):
        self.stopped.set()

    def set_ui_visible(self, visible):
        self.visible.append(visible)

    def log_path(self):
        return Path(self.data_dir) / "logs" / "pulse.log"

    def push(self, **changes):
        self.data.update(changes)
        self.emit("state", self.snapshot())


def _method(name):
    def method(self, *args):
        self.calls.append((name, *args))
        answer = self.answers.get(name)
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return answer
        if name in ("get_state", "refresh_now"):
            return self.snapshot()
        if name == "get_logs":
            return [{"ts": "00:00:00", "level": "info", "message": f"satır {i}"} for i in range(300)]
        if name == "clear_logs":
            return True
        if name == "get_sanitized_diagnostics":
            return "Uygulama: test & deneme"
        return {"ok": True, "message": f"{name} tamam"}

    return method


for _name in (*SERVICE_METHODS, "download_update"):  # the last one is for the host, not the page
    setattr(FakeService, _name, _method(_name))
