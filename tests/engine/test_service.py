"""The host's interface: names, shapes and the small operations."""

import copy
import json

import pytest

from pulse.service import Service
from tests.engine.engine_fakes import World, page

SNAPSHOT_KEYS = {
    "contract_version": str, "overall_status": str, "busy": bool, "busy_message": str, "wifi": dict,
    "internet": dict, "portal": dict, "portal_hints": list, "dns_blocks_quota": bool, "quota_insights": dict,
    "warp": dict, "dns": dict, "bandwidth": dict, "settings": dict, "accounts": list,
    "active_account_id": (str, type(None)), "pending_kick": (dict, type(None)), "yielded_to_other_device": bool,
    "yield_message": str, "app_version": str, "quota_history": list, "legacy_configs": list,
    "notice": str, "other_app_running": bool,
    "auto_logout_at": (int, float, type(None)), "autopilot": dict,
}
INNER_KEYS = {
    "wifi": "connected ssid bssid signal band rx_mbps tx_mbps adapter state",
    "internet": "online captive_portal latency_ms redirect_url",
    "portal": "reachable authenticated owner_name session_time_text session_seconds live_session_seconds login_time "
              "portal_version packages primary social fetched_at error",
    "quota_insights": "low_warning low_threshold_gb today_used_mb",
    "warp": "installed state connected label",
    "dns": "interface mode servers preset_id custom_dns_on using_public_dns presets system_gsb_ip",
    "bandwidth": "rx_kbps tx_kbps session_rx_mb session_tx_mb session_total_mb spark_rx spark_tx",
}


@pytest.mark.parametrize("moment", ["before the first check", "logged in"])
def test_snapshot_shape_b3(world, moment):
    if moment == "logged in":
        world.add()
        world.run(30)
    state = world.state
    assert set(state) == set(SNAPSHOT_KEYS)
    for key, kind in SNAPSHOT_KEYS.items():
        assert isinstance(state[key], kind), key
    for key, names in INNER_KEYS.items():
        assert set(state[key]) == set(names.split()), key
    json.dumps(state)
    assert state == {**copy.deepcopy(state)} and world.service.snapshot() == state


def test_first_state(world):
    state = world.state
    assert (state["overall_status"], state["contract_version"], state["app_version"]) == ("offline", "2.0", "3.2.1")


def test_a_snapshot_is_a_copy(world):
    world.state["wifi"]["ssid"] = "değişti"
    world.state["settings"]["auto_pilot"] = False
    assert world.state["wifi"]["ssid"] == "" and world.state["settings"]["auto_pilot"] is True


def test_used_today_counts_the_whole_day(world):
    world.add()
    world.time.now = 1_800_000_000 // 86400 * 86400 + 9 * 3600
    left = iter(range(20000, 0, -10))
    world.net = "online"
    world.service.connect()
    world.client.page = lambda: page(left=float(next(left)))
    world.run(6 * 3600, step=60)
    state = world.state
    assert len(state["quota_history"]) == 30 and state["quota_insights"]["today_used_mb"] > 600


def test_account_methods(world):
    added = world.service.add_account("Ana", "10000000146", " sifre ")
    account = added["account"]
    assert added["ok"] and account["tc_masked"] == "100******46" and "sifre" not in str(added)
    assert world.service.add_account("Boş", "", "")["ok"] is False
    assert world.service.update_account("yok", label="x") == {"ok": False, "message": "Hesap bulunamadı."}
    assert world.service.switch_account("yok") == {"ok": False, "message": "Hesap bulunamadı."}
    assert world.service.switch_account("", True)["ok"] is False
    assert world.service.connect("yok")["status"] == "no_account"
    assert world.service.delete_account(account["id"]) == {"ok": True}
    assert world.state["accounts"] == [] and "sifre" not in str(world.events)


def test_dns_methods(world):
    service = world.service
    result = service.apply_dns_preset("google")
    assert result["ok"] and result["dns"]["servers"] == ["8.8.8.8", "8.8.4.4"] and result["dns"]["system_gsb_ip"]
    assert service.apply_dns_preset("yok") == {"ok": False, "message": "Geçersiz DNS profili."}
    service.toggle_custom_dns(False)
    service.toggle_custom_dns(True)
    service.apply_custom_dns("4.4.4.4")
    service.toggle_custom_dns(False)
    service.toggle_custom_dns(True)
    service.apply_dns_preset("dhcp")
    google, own = ("apply", "8.8.8.8", "8.8.4.4"), ("apply", "4.4.4.4", "")
    assert world.dns.calls == [google, "restore", google, own, "restore", own, "automatic"]


def test_refused_dns_change_is_reported_and_not_remembered(world):
    world.dns.ok = False
    result = world.service.apply_dns_preset("quad9")
    assert (result["ok"], result["message"], result["dns"]["mode"]) == (False, "UAC onaylanmadı", "dhcp")
    assert world.state["settings"]["last_custom_dns_preset"] == "cloudflare"


def test_quota_button_without_custom_dns_only_flushes(world):
    assert world.service.see_quota_disable_dns()["ok"] and world.dns.calls == ["flush"]


def test_warp_toggle(world):
    assert world.service.toggle_warp()["warp"]["connected"] and not world.service.toggle_warp()["warp"]["connected"]
    world.warp.installed = False
    assert "warp" not in world.service.toggle_warp()


def test_modem_choice_is_saved(world):
    bssid = "aa:bb:cc:dd:ee:07"
    result = world.service.connect_modem("GSBWIFI", bssid, True)
    assert result == {"ok": True, "message": "katıldı", "exact_bssid": True}
    assert world.state["settings"]["preferred_bssid"] == bssid
    assert world.service.connect_wifi() == {"ok": True, "message": "katıldı"}


def test_settings(world):
    assert world.chains == [True]
    result = world.service.update_settings({"tls_chain_fallback": False, "aggressive_retries": 500, "yok": 1})
    assert result["ok"] and result["settings"]["aggressive_retries"] == 20 and world.chains == [True, False]
    world.service.update_settings({"theme": "gece", "verify_ssl": False})
    assert world.chains == [True, False]
    assert world.service.update_settings({"start_with_windows": True})["ok"] and world.autostart.enabled
    world.autostart.ok = False
    failed = world.service.update_settings({"start_with_windows": False, "theme": "kagit"})
    assert (failed["ok"], failed["message"]) == (False, "yazılamadı")
    assert failed["settings"]["start_with_windows"] and failed["settings"]["theme"] == "kagit"


def test_timer_limits(world):
    assert world.service.set_auto_logout(0)["auto_logout_at"] == world.time.now + 60
    assert world.service.set_auto_logout(9999)["auto_logout_at"] == world.time.now + 720 * 60
    assert world.service.set_auto_logout("x")["ok"] is False
    assert world.service.cancel_auto_logout()["ok"] and world.state["auto_logout_at"] is None


def test_update_check_runs_only_when_asked(tmp_path):
    asked = []
    world = World(tmp_path, check_update=lambda: asked.append(1) or {"ok": True, "message": "bakıldı"})
    world.service.start()
    world.service.stop()
    assert not asked
    assert world.service.check_updates()["message"] == "bakıldı" and asked == [1]


def test_takeover_is_told_until_closed(tmp_path, guard):
    guard.original_data_dir.mkdir()
    (guard.original_data_dir / "config.json").write_text('{"version": 2, "accounts": [], "settings": {}}', "utf-8")
    world = World(tmp_path)
    assert "ayarlarınız buraya kopyalandı" in world.state["notice"]
    assert world.service.dismiss_notice() and world.state["notice"] == ""
    assert World(tmp_path).state["notice"] == ""  # the next start says nothing


def test_diagnostics_have_no_personal_data(world):
    world.add("Gizli Etiket")
    world.run(30)
    text = world.service.get_sanitized_diagnostics()
    assert text.startswith("Uygulama: GSB Pulse Hardened v3.2.1") and "Sertifika denetimi: her zaman açık" in text
    assert "Gizli" not in text and "TEST KULLANICI" not in text


def test_damaged_config_is_reported_at_start(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "config.json").write_text("{bozuk", "utf-8")
    world = World(tmp_path)
    world.engine.start = lambda: None
    world.service.start()
    world.service.stop()
    assert "bozuktu" in world.of("notify")[0]["message"]


def test_legacy_files_are_found_once_and_imported(world, tmp_path):
    folder = tmp_path / "profile" / "Desktop" / "gsbwifi"
    folder.mkdir(parents=True)
    (folder / "config.ini").write_text("[Credentials]\nTC_KIMLIK = 10000000146\nSIFRE = a%b\n", "utf-8")
    assert world.state["legacy_configs"] == []
    world.service._find_legacy()
    assert [c["tc_masked"] for c in world.state["legacy_configs"]] == ["100******46"]
    result = world.service.import_legacy()
    assert (result["ok"], result["count"]) == (True, 1) and world.state["legacy_configs"] == []
    assert world.service.connect()["ok"]


def test_default_wiring_uses_the_data_dir_and_touches_nothing(guard):
    service = Service(lambda *_: None)
    try:
        assert service.log_path() == guard.data_dir / "logs" / "pulse.log"
        assert service._dns._state_path == guard.data_dir / "dns.json"
        assert service.get_state()["overall_status"] == "offline"
        service.update_settings({"tls_chain_fallback": False})
        assert len(service._engine.portal._tls) == 1
    finally:
        service.stop()
