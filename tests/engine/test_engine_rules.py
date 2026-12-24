"""Engine rules with a scripted portal client and a virtual clock."""

import pytest

from pulse.portal.client import LoginResult, LogoutResult
from tests.engine.engine_fakes import LOGIN_PAGE, UNREACHABLE, page, ticket

REFUSED = LogoutResult(False, "Portal oturumun kapandığını doğrulamadı.")
MODEM, OTHER = "aa:bb:cc:dd:ee:07", "aa:bb:cc:dd:ee:08"


def raises(error):
    def call(*args, **kwargs):
        raise error
    return call


def limit(world):
    return lambda: LoginResult("needs_kick_confirmation", "Onay bekleniyor", posted=True, kick=ticket(world.time.now))


# -- WARP comes back on every way out


@pytest.mark.parametrize("result", [
    LoginResult("connected", "tamam", "Ali", True), LoginResult("already_connected", "zaten"),
    LoginResult("invalid_credentials", "yanlış"), LoginResult("captcha_required", "captcha"),
    LoginResult("ssl_error", "tls"), LoginResult("unreachable", "yok"), LoginResult("error", "hata"),
    LoginResult("other_device_connected", "form yok"), LoginResult("cancelled", "iptal"),
    raises(RuntimeError("bozuk")), "limit",
])
@pytest.mark.parametrize("policy", ["ask", "never"])
def test_warp_after_every_login_result(world, result, policy):
    world.add()
    world.service.update_settings({"other_device_policy": policy})
    world.warp.on = True
    world.client.results.append(limit(world) if result == "limit" else result)
    world.service.connect()
    assert world.warp.on and world.warp.calls == ["disconnect", "connect"]


def test_warp_after_the_kick_flow(world):
    world.add()
    world.warp.on = True
    world.client.results.append(limit(world))
    world.service.connect()
    assert world.warp.on
    assert world.service.resolve_kick(True)["ok"]
    assert world.warp.on and world.warp.calls == ["disconnect", "connect"] * 2


@pytest.mark.parametrize("outcome", [LogoutResult(True, "kapandı"), REFUSED])
def test_warp_after_logout_and_failed_switch(world, outcome):
    first, second = world.add(), world.add("Yedek", "20000000046", "x", False)
    world.service.connect(first)
    world.warp.on = True
    world.client.logouts.extend([outcome, REFUSED])
    world.service.disconnect()
    world.client.page = page()
    world.service.refresh_now()
    world.service.switch_account(second)
    assert world.warp.on and world.warp.calls == ["disconnect", "connect"] * 2


def test_warp_after_a_failed_wifi_switch(world):
    world.add()
    world.service.update_settings({"auto_switch_wifi": True})
    world.wifi.ssid, world.wifi.joins, world.warp.on, world.client.page = "Ev", False, True, UNREACHABLE
    assert world.service.connect() == {"ok": False, "status": "wifi_failed", "message": "katılamadı"}
    assert world.warp.on


def test_warp_settings(world):
    world.add()
    world.service.update_settings({"pause_warp_for_login": False})
    world.warp.on = True
    world.service.connect()
    assert world.warp.calls == []
    world.warp.on = False
    world.service.connect()
    assert world.warp.calls == []
    world.service.update_settings({"auto_warp": True})
    world.service.connect()
    assert world.warp.calls == ["connect"]


# -- the loop


@pytest.mark.parametrize("target,name", [
    ("wifi", "status"), ("probes", "check_internet"), ("warp", "status"), ("dns", "status"), ("client", "status"),
])
def test_a_failing_check_does_not_end_the_loop(world, monkeypatch, target, name):
    world.add()
    monkeypatch.setattr(world.engine, "running", lambda: True)
    with monkeypatch.context() as broken:
        broken.setattr(getattr(world, target), name, raises(RuntimeError("bozuk")))
        world.run(120)
        assert world.engine.alive()
        world.run(400)
        assert not world.state["autopilot"]["alive"]  # nothing has been watched for minutes
        assert world.time.now - world.state["autopilot"]["heartbeat_at"] > 400
    world.run(120)
    assert world.state["autopilot"]["alive"] and world.state["overall_status"] == "connected"


@pytest.mark.parametrize("step", ["_timer_step", "_check_step", "_autopilot_step"])
def test_a_failing_step_does_not_stop_the_others(world, monkeypatch, step):
    world.add()
    monkeypatch.setattr(world.engine, "running", lambda: True)
    index = [s.__name__ for s, _ in world.engine._steps].index(step)
    good = world.engine._steps[index]
    calls = []

    def broken():
        calls.append(world.time.now)
        raise RuntimeError("bozuk")

    broken.__name__ = step
    world.engine._steps[index] = (broken, good[1])
    world.run(600)
    assert 5 <= len(calls) <= 15  # backs off
    assert (world.time.now - world.engine._checked_at < 30) == (step != "_check_step")
    assert not world.engine.alive()
    world.engine._steps[index] = good
    world.run(120)
    assert world.engine.alive() and world.client.count("login") == 1


def test_errors_inside_operations_are_survived(world):
    world.add()
    world.client.results.extend([raises(RuntimeError("bozuk"))] * 2)
    assert world.service.connect() == {
        "ok": False, "status": "error", "message": "Beklenmeyen bir hata oluştu. Ayrıntılar kayıt dosyasında.",
    }
    world.run(200)
    assert world.client.count("login") == 3 and world.state["overall_status"] == "connected"
    assert any("RuntimeError" in e["message"] for e in world.service.get_logs())


def test_a_failing_ui_callback_changes_nothing(world):
    world.add()
    world.engine._emit_event = raises(RuntimeError("pencere yok"))
    assert world.service.connect()["ok"]
    world.run(60)


def test_a_full_disk_does_not_blind_the_autopilot(world, monkeypatch):
    world.add()
    monkeypatch.setattr(world.service._vault, "_write_json", raises(OSError("dolu")))
    world.run(60)
    assert world.state["overall_status"] == "connected"


def test_stale_check_results_are_dropped(world):
    world.add()

    def connect_meanwhile():
        world.client.page = LOGIN_PAGE
        world.service.connect()
        return LOGIN_PAGE  # what the slow check saw before the login

    world.client.page = connect_meanwhile
    assert world.engine.look(portal=True) is False
    assert world.state["portal"]["authenticated"]


def test_an_older_check_never_replaces_a_newer_one(world):
    def newer_first():
        world.client.page = page()
        assert world.engine.look(portal=True)
        return LOGIN_PAGE

    world.client.page = newer_first
    assert world.engine.look(portal=True) is False
    assert world.state["portal"]["authenticated"]


def test_a_waiting_user_command_goes_first(world):
    """The unattended login is asked to stop, then the click runs."""
    world.add()
    seen = []

    def autopilot_running():
        assert world.engine._op.preemptible
        world.engine._worker = object()  # a click from another thread only queues
        from pulse.worker import Command, Future
        seen.append(world.engine._interrupt.is_set())
        with world.engine._cond:
            world.engine._queued = Command(lambda: seen.append("click") or {"ok": True}, future=Future())
            world.engine._interrupt.set()
        return LoginResult("cancelled", "Giriş iptal edildi.")

    world.client.results.append(autopilot_running)
    world.engine.step()
    world.engine.step()
    world.engine._worker = None
    assert seen == [False, "click"] and world.intent == "active"


# -- Auto-Pilot details


def test_no_account_no_action(world):
    world.run(600)
    assert world.client.count("login") == 0
    assert world.service.connect()["status"] == "no_account"


def test_undecryptable_account(world):
    account = world.add()
    world.service._vault._find(account)["pw_enc"] = "bozuk"
    answer = world.service.connect()
    assert (answer["ok"], answer["status"]) == (False, "decrypt_failed") and "yeniden yazın" in answer["message"]
    world.run(600)
    assert world.intent == "rejected" and "yeniden yazın" in world.state["yield_message"]
    assert world.state["autopilot"]["reason"] == "credentials_unreadable"
    assert world.client.count("login") == 0
    world.service.update_account(account, password="yeni")
    world.run(30)
    assert world.client.count("login") == 1


def test_attempts_are_25_seconds_apart(world):
    world.add()
    times = []
    failing = lambda: times.append(world.time.now) or LoginResult("unreachable", "yok")  # noqa: E731
    world.client.results.extend([failing] * 100)
    world.service.update_settings({"check_interval_sec": 5})
    world.run(600)
    assert len(times) > 5 and all(b - a >= 30 for a, b in zip(times, times[1:]))


@pytest.mark.parametrize("status,minimum", [("ssl_error", 300), ("captcha_required", 180)])
def test_long_cooldowns(world, status, minimum):
    world.add()
    world.client.results.extend([LoginResult(status, "x")] * 50)
    world.run(3600)
    assert 3600 / (minimum + 30) - 1 <= world.client.count("login") <= 3600 / minimum + 1


def test_interrupted_posting_run_still_waits(world):
    world.add()
    world.client.results.append(LoginResult("cancelled", "iptal", posted=True, silent_rejections=1, posts=1))
    world.run(500)
    assert world.client.count("login") == 1 and world.intent == "cooldown"


def test_deleting_another_account_does_not_lift_a_rejection(world):
    world.add()
    other = world.add("Yedek", "20000000046", "x", False)
    world.client.results.append(LoginResult("invalid_credentials", "yanlış"))
    world.run(30)
    world.service.delete_account(other)
    assert world.intent == "rejected"


def test_autopilot_off_does_nothing_and_shows_no_pause(world):
    world.add()
    world.service.update_settings({"auto_pilot": False})
    world.service.disconnect()
    world.run(600)
    assert world.client.count("login") == 0 and not world.state["yielded_to_other_device"]


def test_successful_login_clears_an_open_prompt(world):
    world.add()
    world.client.results.append(limit(world))
    world.service.connect()
    assert world.state["pending_kick"]
    assert world.service.connect()["ok"] and world.state["pending_kick"] is None


def test_busy_keeps_the_prompt(world):
    world.add()
    world.client.results.append(limit(world))
    world.service.connect()
    answers = []
    world.engine.call(lambda: answers.append(world.service.resolve_kick(True)) or {"ok": True})
    assert answers[0]["status"] == "busy" and world.state["pending_kick"]
    assert world.service.resolve_kick(True)["ok"]
    assert world.client.calls[-3][0] == "ticket" and world.client.calls[-3][1].device_summary.startswith("Telefon")


def test_prompt_of_a_deleted_account_is_dropped(world):
    account = world.add()
    world.client.results.append(limit(world))
    world.service.connect()
    world.service.delete_account(account)
    assert world.state["pending_kick"] is None


# -- target Wi-Fi


def test_missing_wifi_is_joined_with_backoff(world):
    world.add()
    world.service.update_settings({"auto_switch_wifi": True})
    world.wifi.connected, world.wifi.joins = False, False
    world.net, world.client.page = "offline", UNREACHABLE
    world.run(3600)
    assert 6 <= world.wifi.calls.count(("connect", "GSBWIFI")) <= 12
    world.wifi.joins = True
    world.run(700)
    world.net, world.client.page = "auto", LOGIN_PAGE
    world.run(60)
    assert world.state["overall_status"] == "connected"


def test_autopilot_does_not_touch_the_wifi_by_default(world):
    world.add()
    world.wifi.connected, world.net, world.client.page = False, "offline", UNREACHABLE
    world.run(600)
    assert world.wifi.calls == []


@pytest.mark.parametrize("in_range,joined", [
    (MODEM, [("connect_ap", "GSBWIFI", MODEM)]), (OTHER, [("connect", "GSBWIFI")]),
])
def test_preferred_modem(world, in_range, joined):
    world.add()
    world.service.update_settings({"auto_switch_wifi": True, "preferred_bssid": MODEM.upper()})
    world.wifi.ssid, world.client.page = "Ev", UNREACHABLE
    world.wifi.aps = [{"ssid": "GSBWIFI", "bssid": in_range}]
    assert world.service.connect()["ok"]
    assert world.wifi.calls == ["scan", *joined]
    assert world.state["settings"]["preferred_bssid"] == MODEM.upper()


def test_no_wifi_switch_while_the_portal_answers(world):
    world.add()
    world.service.update_settings({"auto_switch_wifi": True})
    world.wifi.ssid = "Yurt"
    assert world.service.connect()["ok"] and world.wifi.calls == []
