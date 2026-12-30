"""Facade for the window host: every bridge method as a plain method, events by callback."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import threading
import time
from typing import Any

from pulse import update
from pulse.engine import Engine
from pulse.portal.client import PortalClient
from pulse.portal.tls import context_factories
from pulse.store.log import AppLog
from pulse.store.takeover import take_over
from pulse.store.vault import Vault
from pulse.system import dns as dns_module
from pulse.system import original, paths, probes as probes_module
from pulse.system.autostart import Autostart
from pulse.system.dns import DNS_PRESETS, Dns
from pulse.system.traffic import TrafficMeter, active_adapter_name
from pulse.system.warp import Warp
from pulse.system.wifi import Wifi
from pulse.version import APP_NAME, __version__, windows_name
from pulse.worker import Result

DNS_STATE_FILE = "dns.json"  # also what the uninstaller's --restore-dns needs


def _portal(chain_fallback: bool, sleep: Callable[[float], None]) -> PortalClient:
    return PortalClient(tls=context_factories(chain_fallback), sleep=sleep)


class Service:
    """`emit(event_type, payload)` may be called from any thread. Everything after `data_dir` is for tests."""

    def __init__(
        self, emit: Callable[[str, Any], None], *, data_dir: Path | str | None = None, protector: Any = None,
        make_portal: Callable[..., Any] = _portal, wifi: Any = None, dns: Any = None, warp: Any = None,
        probes: Any = probes_module, traffic: Any = None, autostart: Any = None,
        resolve: Callable[[], str] = dns_module.resolve_portal_ip,
        benchmark: Callable[[], dict[str, Any]] = dns_module.benchmark,
        other_app: Callable[[], bool] = original.is_running, check_update: Callable[[], dict[str, Any]] = update.check,
        download_update: Callable[[Path], dict[str, Any]] = update.download,
        clock: Callable[[], float] = time.time, monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None, spawn: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        folder = Path(data_dir) if data_dir else paths.data_dir()
        self._folder, self._download_update = folder, download_update
        taken_over = take_over(folder, paths.data_dir().with_name(paths.ORIGINAL_DIR_NAME))  # before anything creates it
        self._log = AppLog(folder / "logs")
        self._vault = Vault(folder, protector, self._log.redactor, clock)
        self._wifi = wifi or Wifi()
        self._dns = dns or Dns(folder / DNS_STATE_FILE, self._wifi.interface_guid)
        self._warp = warp or Warp()
        self._probes, self._benchmark, self._check_update = probes, benchmark, check_update
        self._autostart = autostart or Autostart()
        self._engine = Engine(
            vault=self._vault, log=self._log, emit=emit, make_portal=make_portal, wifi=self._wifi, dns=self._dns,
            warp=self._warp, probes=probes, resolve=resolve, clock=clock, monotonic=monotonic, sleep=sleep, spawn=spawn,
            other_app=other_app,
            traffic=traffic or TrafficMeter(lambda: active_adapter_name(self._wifi.interface_guid())),
        )
        self._engine.notice = taken_over
        self._clock = clock
        self._log.on_entry = lambda entry: self._engine.emit("log", entry)

    # -- lifecycle

    def start(self) -> None:
        self._log.install_exception_hooks()
        self._log.add("info", f"{APP_NAME} başlatıldı. Wi-Fi, DNS ve giriş sayfasına bakılıyor…")
        if self._engine.notice:
            self._log.add("info", self._engine.notice)
        self._tell_notices()
        autostart = self._autostart.is_enabled()
        if self._vault.settings()["start_with_windows"] != autostart:
            try:
                self._vault.update_settings({"start_with_windows": autostart})
            except OSError:
                self._log.add("warn", "Ayarlar kaydedilemedi.")
        if not self._vault.accounts():  # once, at first run
            threading.Thread(target=self._find_legacy, daemon=True, name="pulse-legacy").start()
        self._engine.start()

    def stop(self) -> None:
        """The log stays open: a crash that ends the app is written after this."""
        self._engine.stop()

    def close_log(self) -> None:
        self._log.close()

    def set_ui_visible(self, visible: bool) -> None:
        self._engine.visible = bool(visible)
        if visible:
            self._engine.publish()

    def _find_legacy(self) -> None:
        self.discover_legacy()
        self._engine.publish()

    def _tell_notices(self) -> None:
        while self._vault.notices:
            message = self._vault.notices.pop(0)
            self._log.add("warn", message)
            self._engine.notify("warn", APP_NAME, message)

    def dismiss_notice(self) -> bool:
        self._engine.notice = ""
        self._engine.publish()
        return True

    # -- state and log

    def get_state(self) -> dict[str, Any]:
        return self._engine.snapshot()

    snapshot = get_state

    def refresh_now(self) -> dict[str, Any]:
        if not self._engine.busy:  # an operation looks for itself
            self._engine.look(portal=True)
            self._engine.publish()
            self._engine.wake()
        return self.get_state()

    def get_logs(self) -> list[dict[str, str]]:
        return self._log.entries()

    def clear_logs(self) -> bool:
        self._log.clear()
        return True

    def log_path(self) -> Path:
        return self._log.path

    def get_sanitized_diagnostics(self) -> str:
        state = self.get_state()
        wifi = state["wifi"]
        band = wifi["band"] or ("Bağlı" if wifi["connected"] else "Yok")
        chain = "açık" if state["settings"]["tls_chain_fallback"] else "kapalı"
        return self._log.redactor(
            f"Uygulama: {APP_NAME} v{__version__}\n"
            f"Sistem: {windows_name()}\n"
            f"Durum: {state['overall_status']} | Wi-Fi: {band}\n"
            f"Sertifika denetimi: her zaman açık (yedek sertifika {chain})\n"
            f"Son giriş sayfası hatası: {state['portal']['error'] or self._engine.portal.last_error or 'Yok'}"
        )

    # -- session

    def connect(self, account_id: str | None = None) -> Result:
        return self._engine.connect(account_id)

    def takeover(self) -> Result:
        """`Bu Cihaza Geç`: kicks without asking, whatever the policy."""
        return self._engine.connect(takeover=True)

    def disconnect(self) -> Result:
        return self._engine.logout()

    def resolve_kick(self, confirm: bool, remember_auto: bool = False) -> Result:
        return self._engine.resolve_kick(bool(confirm), bool(remember_auto))

    def set_auto_logout(self, minutes: int) -> Result:
        try:
            minutes = max(1, min(720, int(minutes)))
        except (TypeError, ValueError, OverflowError):
            return {"ok": False, "message": "Geçersiz süre."}
        at = self._clock() + minutes * 60
        self._engine.set_logout_time(at)
        self._log.add("info", f"Zamanlayıcı kuruldu: oturum {minutes} dakika sonra kapatılacak.")
        self._engine.publish()
        return {"ok": True, "auto_logout_at": at, "message": f"Oturum {minutes} dakika sonra kapatılacak."}

    def cancel_auto_logout(self) -> Result:
        self._engine.set_logout_time(None)
        self._log.add("info", "Zamanlayıcı iptal edildi.")
        self._engine.publish()
        return {"ok": True, "message": "Zamanlayıcı iptal edildi."}

    # -- WARP and Wi-Fi

    def toggle_warp(self) -> Result:
        def run() -> Result:
            before = self._warp.status()
            if not before["installed"]:
                return {"ok": False, "message": "Cloudflare WARP bu bilgisayarda kurulu değil."}
            result = self._warp.disconnect() if before["connected"] else self._warp.connect()
            self._log.add("info" if result["ok"] else "error", result["message"])
            warp = self._warp.status()
            self._engine.update(warp=warp)
            return {**result, "warp": warp}

        return self._engine.call(run)

    def connect_wifi(self, ssid: str | None = None) -> Result:
        configured = self._vault.settings()["target_ssid"]
        target = ssid or configured
        return self._engine.call(
            lambda: self._after_join(self._wifi.connect(target, target_ssid=configured)), f"{target} Wi-Fi ağına bağlanılıyor…"
        )

    def scan_wifi(self) -> list[str]:
        return self._wifi.ssids()

    def scan_modems(self, active_scan: bool = True) -> dict[str, Any]:
        self._log.add("info", "Yakındaki modemler aranıyor…")
        found = self._wifi.scan(active=bool(active_scan))
        if found["ok"]:
            counts = f"{found['gsb_count']} GSB modemi, toplam {found['total_count']} modem"
            self._log.add("info", f"Arama bitti: {counts}.")
        else:
            self._log.add("warn", found["error"])
        return found

    def connect_modem(self, ssid: str, bssid: str, save_preferred: bool = False) -> Result:
        def run() -> Result:
            result = self._wifi.connect_ap(ssid, bssid, target_ssid=self._vault.settings()["target_ssid"])
            if result["ok"] and save_preferred:
                self._vault.update_settings({"preferred_bssid": bssid})
            return self._after_join(result)

        return self._engine.call(run, "Modeme bağlanılıyor…", busy_message="Başka bir ağ işlemi sürüyor.")

    def _after_join(self, result: Result) -> Result:
        self._log.add("success" if result["ok"] else "warn", result["message"])
        self._engine.update(wifi=self._wifi.status())
        return result

    # -- DNS and network tools

    def get_dns_status(self) -> dict[str, Any]:
        return self._dns.status()

    def benchmark_dns(self) -> dict[str, Any]:
        self._log.add("info", "DNS hız karşılaştırması başladı…")
        result = self._benchmark()
        fastest = result["fastest"]
        if fastest:
            self._log.add("info", f"En hızlı DNS: {fastest['name']} ({fastest['latency_ms']} ms)")
        return result

    def _change_dns(self, change: Callable[[], Result], remember: dict[str, str] | None = None) -> Result:
        def run() -> Result:
            result = change()
            self._log.add("success" if result["ok"] else "warn", result["message"])
            if result["ok"] and remember:
                self._vault.update_settings(remember)
            return {**result, "dns": self._engine.read_dns()}

        return self._engine.call(run)

    def apply_dns_preset(self, preset_id: str) -> Result:
        preset = next((p for p in DNS_PRESETS if p["id"] == preset_id), None)
        if preset is None:
            return {"ok": False, "message": "Geçersiz DNS profili."}
        if preset_id == "dhcp":
            return self._change_dns(self._dns.set_automatic)
        return self._change_dns(
            lambda: self._dns.apply(preset["primary"], preset["secondary"]), {"last_custom_dns_preset": preset_id}
        )

    def apply_custom_dns(self, primary: str, secondary: str = "") -> Result:
        return self._change_dns(lambda: self._dns.apply(primary, secondary), {
            "last_custom_dns_preset": "custom", "custom_dns_primary": primary, "custom_dns_secondary": secondary or "",
        })

    def toggle_custom_dns(self, enable: bool) -> Result:
        if not enable:
            return self._change_dns(self._dns.restore)
        settings = self._vault.settings()
        if settings["last_custom_dns_preset"] == "custom" and settings["custom_dns_primary"]:
            return self.apply_custom_dns(settings["custom_dns_primary"], settings["custom_dns_secondary"])
        preset = settings["last_custom_dns_preset"]
        return self.apply_dns_preset("cloudflare" if preset == "custom" else preset)

    def see_quota_disable_dns(self) -> Result:
        def run() -> Result:
            if self._dns.status()["custom_dns_on"]:
                self._log.add("info", "Kotayı görmek için özel DNS kapatılıyor (Windows bir kez izin ister)…")
                result = self._dns.set_automatic()
                if not result["ok"]:
                    self._log.add("warn", result["message"])
                    return result
            else:
                self._log.add("info", "Özel DNS zaten kapalı; DNS önbelleği temizlenip giriş sayfasına yeniden bakılıyor…")
                self._dns.flush()
            self._engine.look(portal=True)
            portal = self._engine.facts.portal
            if portal.authenticated:
                return {"ok": True, "message": "Özel DNS kapatıldı, kotanız okundu."}
            if portal.reachable:
                return {"ok": True, "message": "Özel DNS kapatıldı, giriş sayfasına artık ulaşılıyor."}
            return {"ok": False, "message": (
                "Özel DNS kapatıldı ama giriş sayfasının adresi hâlâ bulunamıyor."
            )}

        return self._engine.call(run)

    def flush_dns(self) -> Result:
        def run() -> Result:
            result = self._dns.flush()
            self._log.add("info" if result["ok"] else "error", result["message"])
            return result

        return self._engine.call(run)

    def run_ping_suite(self) -> dict[str, Any]:
        return self._probes.ping_suite()

    def run_speed_test(self) -> dict[str, Any]:
        self._log.add("info", "Hız ölçümü başladı…")
        result = self._probes.speed_test()
        self._log.add("success" if result["ok"] else "warn", result["message"])
        return result

    def check_updates(self) -> dict[str, Any]:
        """Only ever called by the button."""
        result = self._check_update()
        self._log.add("info" if result["ok"] else "warn", result["message"])
        return result

    def download_update(self) -> dict[str, Any]:
        """Only ever called by the button. The host runs the installer."""
        result = self._download_update(self._folder / "update")
        self._log.add("info" if result["ok"] else "warn", result["message"])
        return result

    # -- accounts

    def _has_account(self, account_id: str) -> bool:
        return any(a["id"] == account_id for a in self._vault.accounts())

    def add_account(self, label: str, tc: str, password: str, make_active: bool = True) -> Result:
        try:
            account = self._vault.add_account(label, tc, password, make_active)
        except ValueError as error:
            return {"ok": False, "message": str(error)}
        except OSError:
            return {"ok": False, "message": "Hesap kaydedilemedi."}
        self._log.add("info", "Hesap eklendi.")
        self._engine.account_changed(account["id"])
        return {"ok": True, "account": account}

    def update_account(self, account_id: str, label: str = "", tc: str = "", password: str = "") -> Result:
        try:
            if not self._vault.update_account(account_id, label or None, tc or None, password or None):
                return {"ok": False, "message": "Hesap bulunamadı."}
        except OSError:
            return {"ok": False, "message": "Hesap kaydedilemedi."}
        self._engine.account_changed(account_id)
        return {"ok": True}

    def delete_account(self, account_id: str) -> Result:
        was_active = account_id == self._vault.active_account_id()
        try:
            if not self._vault.delete_account(account_id):
                return {"ok": False, "message": "Hesap bulunamadı."}
        except OSError:
            self._log.add("error", "Hesap silinemedi.")
            return {"ok": False, "message": "Hesap silinemedi. Lütfen yeniden deneyin."}
        self._log.add("info", "Bir kayıtlı hesap silindi.")
        self._engine.account_deleted(account_id, was_active)
        return {"ok": True}

    def switch_account(self, account_id: str, auto_connect: bool = True) -> Result:
        if not self._has_account(account_id):
            return {"ok": False, "message": "Hesap bulunamadı."}
        if auto_connect:
            return self._engine.switch_account(account_id)
        self._vault.set_active_account(account_id)
        self._engine.account_changed(account_id)
        return {"ok": True}

    def discover_legacy(self) -> list[dict[str, str]]:
        self._engine.legacy_configs = self._vault.find_legacy_configs()
        return self._engine.legacy_configs

    def import_legacy(self) -> dict[str, Any]:
        imported = self._vault.import_legacy_configs()
        self._tell_notices()
        if not imported:
            return {"ok": False, "count": 0, "message": "Bu bilgisayarda eski hesap dosyası bulunamadı."}
        self._log.add("success", f"Eski sürümden {len(imported)} hesap alındı ve şifreli olarak kaydedildi.")
        self._log.add("warn", "Eski config.ini dosyaları şifrenizi açıkça gösterir ve silinmedi; kendiniz silmeniz iyi olur.")
        self._engine.account_changed(self._vault.active_account_id() or "")
        return {"ok": True, "count": len(imported), "accounts": imported}

    # -- settings

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            return {"ok": False, "message": "Geçersiz ayar."}
        patch, failure = dict(patch), None
        if "start_with_windows" in patch:
            result = self._autostart.set_enabled(bool(patch["start_with_windows"]))
            if not result["ok"]:
                failure = result["message"]
                del patch["start_with_windows"]
        chain = self._vault.settings()["tls_chain_fallback"]
        settings = self._vault.update_settings(patch)
        if settings["tls_chain_fallback"] != chain:
            self._engine.rebuild_portal()
        self._engine.publish()
        self._engine.wake()
        if failure:
            self._log.add("error", failure)
            return {"ok": False, "message": failure, "settings": settings}
        return {"ok": True, "settings": settings}
