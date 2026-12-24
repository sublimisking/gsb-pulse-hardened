"""End to end in virtual time: service, engine and the real portal client against the fake portal."""

import pytest

from pulse.engine import (
    PAUSED_BY_LOGOUT, PAUSED_BY_REJECTION, STOPPED_AFTER_POSTS, WAITING_AFTER_POST, YIELDED, YIELDED_SOON,
)
from pulse.portal.client import _NetworkError
from pulse.version import APP_NAME
from tests.engine.engine_fakes import Time, dorm
from tests.fakeportal import OWNER, PASSWORD, TC, FakePortal

HOUR = 3600
LOGIN = "/login.html"
CHECK = "/j_spring_security_check"
TC2 = "20000000046"


# -- login and staying online


def test_login_by_click(home, portal):
    result = home.service.connect()
    assert result == {
        "ok": True, "status": "connected", "message": "İnternete bağlandınız.", "kicked": False,
    }
    state = home.state
    assert (state["overall_status"], state["busy"]) == ("connected", False)
    assert state["portal"]["owner_name"] == OWNER and state["portal"]["primary"]["total_mb"] == 32768.0
    assert state["accounts"][0]["last_owner_name"] == OWNER and len(state["quota_history"]) == 1
    assert [n["title"] for n in home.of("notify")] == [APP_NAME] and home.traffic.resets == 1
    messages = [s["busy_message"] for s in home.of("state") if s["busy"]]
    assert "Giriş yapılıyor (1/6. deneme)…" in messages


def test_autopilot_logs_in_and_stays_quiet(home, portal):
    home.run(HOUR)
    assert portal.credential_posts == 1 and home.state["overall_status"] == "connected"
    assert len(home.of("notify")) == 1 and home.traffic.resets == 1


def test_drop_and_reconnect(home, portal):
    home.run(60)
    portal.logout_device("this")
    home.run(60)
    assert portal.credential_posts == 2 and home.state["overall_status"] == "connected"
    assert home.traffic.resets == 2


@pytest.mark.parametrize("variant,posts", [("redirect", 1), ("page", 1), ("silent", 6)])
def test_wrong_password_is_not_repeated_for_hours(home, portal, variant, posts):
    portal.scenario.wrong_password = variant
    portal.accounts[TC] = "baska"
    home.run(3 * HOUR)
    assert portal.credential_posts == posts
    state = home.state
    assert (home.intent, state["yielded_to_other_device"]) == ("rejected", True)
    assert (state["autopilot"]["reason"], state["yield_message"]) == (
        ("not_accepted_stopped", STOPPED_AFTER_POSTS) if variant == "silent" else ("password_rejected", PAUSED_BY_REJECTION)
    )

    home.wifi.connected = False  # rejoining the Wi-Fi is no reason to try again
    home.run(60)
    home.wifi.connected = True
    home.run(120)
    assert portal.credential_posts == posts

    account = state["accounts"][0]["id"]
    assert home.service.update_account(account, password="baska") == {"ok": True}
    home.run(60)
    assert home.state["overall_status"] == "connected" and portal.credential_posts == posts + 1


def reject_silently(home, portal, monkeypatch, then_timeout):
    """Every password post falls back to the login page; optionally the portal then hangs until the run ends."""
    portal.scenario.wrong_password = "silent"
    portal.accounts[TC] = "baska"
    client, hanging, starts = home.engine.portal, [], []
    login, submit, request = client.login, client._submit, client._request

    def one_run(*args, **kwargs):
        starts.append(home.time.now)
        try:
            return login(*args, **kwargs)
        finally:
            hanging.clear()

    def one_post(*args):
        result = submit(*args)
        hanging.append(then_timeout)
        return result

    def one_request(*args, **kwargs):
        if any(hanging):
            raise _NetworkError(timeout=True)
        return request(*args, **kwargs)

    monkeypatch.setattr(client, "login", one_run)
    monkeypatch.setattr(client, "_submit", one_post)
    monkeypatch.setattr(client, "_request", one_request)
    return starts


@pytest.mark.parametrize("then_timeout,answered", [(False, 6), (True, 3)])
def test_new_password_waits_10_and_30_minutes_then_stops(home, portal, monkeypatch, then_timeout, answered):
    """With the timeouts, each run posts twice as well: once answered, once directly into the void."""
    starts = reject_silently(home, portal, monkeypatch, then_timeout)
    home.run(60)
    state = home.state
    assert (home.intent, state["yielded_to_other_device"]) == ("cooldown", True)
    assert state["yield_message"] == WAITING_AFTER_POST and state["autopilot"]["reason"] == "not_accepted_waiting"
    home.wifi.connected = False
    home.run(60)
    home.wifi.connected = True
    home.run(4 * HOUR)
    assert portal.credential_posts == answered and home.engine._posts == 6 and home.intent == "rejected"
    first, second = starts[1] - starts[0], starts[2] - starts[1]
    assert len(starts) == 3 and 600 <= first < 700 and 1800 <= second < 1900


@pytest.mark.parametrize("hours_since_success,wait", [(1, 600), (25, 1800)])
def test_overload_and_a_proven_password_never_stop_n01_item1(home, portal, monkeypatch, hours_since_success, wait):
    """After 40 posts: 10 minutes between runs if the account worked within the last 24 hours, otherwise 30."""
    assert home.service.connect()["ok"]
    portal.logout_device("this")
    account = home.service._vault._data["accounts"][0]
    account["last_sync"] = account["last_accepted"] = home.time.now - hours_since_success * HOUR
    starts = reject_silently(home, portal, monkeypatch, then_timeout=False)
    home.run(6 * HOUR)
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert 120 <= gaps[0] < 160 and 300 <= gaps[1] < 340 and all(600 <= g < 640 for g in gaps[2:18])
    assert all(wait <= g < wait + 40 for g in gaps[-5:]) and home.intent == "cooldown"  # 40 posts reached
    assert home.state["yield_message"] == WAITING_AFTER_POST
    portal.accounts[TC] = PASSWORD
    home.run(1900)
    assert home.state["overall_status"] == "connected" and home.engine._posts == 0


def test_silent_once_then_autopilot_recovers_by_itself(home, portal, monkeypatch):
    reject_silently(home, portal, monkeypatch, then_timeout=True)
    home.run(60)
    portal.accounts[TC] = PASSWORD
    home.run(500)
    assert portal.sessions == {}
    home.run(200)
    state = home.state
    assert portal.sessions == {"this": TC} and state["yield_message"] == state["autopilot"]["reason"] == "" and home.engine._failed_runs == 0


def test_silent_wait_ends_with_an_account_edit(home, portal, monkeypatch):
    reject_silently(home, portal, monkeypatch, then_timeout=False)
    home.run(60)
    home.service.update_account(home.state["accounts"][0]["id"], password="baska")
    home.run(60)
    assert portal.sessions == {"this": TC}


def test_a_click_is_not_counted_but_starts_the_same_wait(home, portal, monkeypatch):
    reject_silently(home, portal, monkeypatch, then_timeout=True)
    home.run(60)
    for _ in range(6):
        assert home.service.connect()["status"] == "unreachable" and home.intent == "cooldown"
    assert home.engine._posts == 2  # Auto-Pilot's own run only
    home.run(5 * HOUR)
    assert home.engine._posts == 6 and home.intent == "rejected"
    seen = portal.credential_posts
    home.service.connect()  # the click may post, Auto-Pilot still may not
    home.run(HOUR)
    assert portal.credential_posts == seen + 1 and home.intent == "rejected"


def test_busy_hour_ends_connected(home, portal):
    portal.fail("503", 3, path=LOGIN)
    portal.fail("reset", 1, path=CHECK)
    assert home.service.connect()["ok"]
    assert portal.credential_posts <= 2


@pytest.mark.parametrize("silent_for,back_within", [(900, 120), (3 * HOUR, 1900)])
def test_portal_silent_for_long_then_back(home, portal, silent_for, back_within):
    home.service.connect()
    portal.logout_device("this")
    portal.fail("503", 10**6)
    home.run(silent_for)
    assert home.intent in ("active", "cooldown") and home.state["overall_status"] == "portal_login_needed"
    portal._failures.clear()
    home.run(back_within)
    assert home.state["overall_status"] == "connected"


def test_quota_exhausted(home, portal):
    portal.scenario.packages = [("social", 5120.0, 100.0), ("general", 32768.0, 0.0)]
    home.run(HOUR)
    state = home.state
    assert portal.credential_posts == 1 and len(portal.requests_to(LOGIN)) <= 6
    assert state["overall_status"] == "authenticated_limited" and state["quota_insights"]["low_warning"]
    assert any("kotanız bitmiş" in hint for hint in state["portal_hints"])
    assert [n["title"] for n in home.of("notify")].count("Kotanız azaldı") == 1


def test_session_open_but_probe_captive_does_not_log_in(home, portal):
    home.run(30)
    home.net = "captive"
    home.run(HOUR)
    assert portal.credential_posts == 1 and home.state["overall_status"] == "authenticated_limited"
    assert len(home.of("notify")) == 1


def test_foreign_captive_network_gets_no_login(home, portal):
    home.wifi.ssid = "Kafe"
    home.net = "captive"
    home.run(HOUR)
    assert portal.requests == [] and home.intent == "active"


def test_foreign_name_blocks_even_with_a_real_login_page(home, portal, monkeypatch):
    monkeypatch.setattr(home.engine.portal, "_blocked", lambda: False)
    home.wifi.ssid = "Kafe"
    home.run(HOUR)
    assert home.engine.facts.portal.login_page and portal.requests_to(LOGIN)
    assert portal.credential_posts == 0


def test_location_permission_denied(home, portal):
    home.wifi.denied = True
    home.run(60)
    assert portal.credential_posts == 1
    portal.logout_device("this")
    portal.fail("503", 1)
    home.net = "captive"
    home.run(9)
    assert any("konum izni" in hint for hint in home.state["portal_hints"])


# -- logout


def test_logout_lasts_until_the_wifi_is_rejoined(home, portal):
    home.run(30)
    assert home.service.disconnect() == {"ok": True, "message": "Oturum kapatıldı."}
    home.run(HOUR)
    state = home.state
    assert portal.sessions == {} and portal.credential_posts == 1 and home.intent == "paused_logout"
    assert state["yielded_to_other_device"] and state["yield_message"] == PAUSED_BY_LOGOUT
    assert state["autopilot"]["reason"] == "logout"
    assert state["overall_status"] == "portal_login_needed"

    home.wifi.connected = False
    home.run(60)
    home.wifi.connected = True
    home.run(60)
    assert portal.sessions == {"this": TC} and home.intent == "active"


def test_timer_keeps_trying_until_the_portal_confirms(home, portal):
    home.run(30)
    portal.scenario.logout_result = "ignored"
    at = home.service.set_auto_logout(30)["auto_logout_at"]
    home.run(1700)
    assert portal.logout_posts == 0
    home.run(300)
    assert portal.logout_posts >= 3 and home.state["auto_logout_at"] == at
    assert [n["title"] for n in home.of("notify")].count("Oturum kapatılamadı") == 1
    portal.scenario.logout_result = "ok"
    home.run(400)
    assert portal.sessions == {} and home.state["auto_logout_at"] is None
    home.run(HOUR)
    assert portal.credential_posts == 1


def test_timer_waits_for_a_busy_engine(home, portal):
    home.run(30)
    home.service.set_auto_logout(1)

    def slow_change():
        home.time.sleep(300)  # the timer runs out meanwhile
        assert home.service.connect()["status"] == "busy"
        return {"ok": True, "message": ""}

    home.engine.call(slow_change)
    assert portal.sessions and home.state["auto_logout_at"]
    home.run(3)
    assert portal.sessions == {} and home.state["auto_logout_at"] is None


def test_user_connect_overrides_an_overdue_timer(home, portal):
    home.run(30)
    portal.scenario.logout_result = "ignored"
    home.service.set_auto_logout(1)
    home.run(120)
    assert home.service.connect()["ok"]
    portal.scenario.logout_result = "ok"
    home.run(HOUR)
    assert portal.sessions == {"this": TC} and home.state["auto_logout_at"] is None


# -- one session, two devices


def test_ask_then_confirm(home, portal):
    portal.login_device("phone")
    result = home.service.connect()
    assert (result["ok"], result["status"]) == (False, "needs_kick_confirmation")
    assert "10.22.4.18" in result["device_summary"]
    prompt = home.of("kick_prompt")[0]
    assert home.state["pending_kick"] == prompt and set(prompt) == {"device_summary", "source", "created_at"}
    home.run(80)
    assert portal.sessions == {"phone": TC} and portal.kick_posts == 0  # waits for the answer

    done = home.service.resolve_kick(True, True)
    assert (done["ok"], done["kicked"]) == (True, True) and portal.sessions == {"this": TC}
    state = home.state
    assert state["pending_kick"] is None and state["settings"]["other_device_policy"] == "auto"


def test_ask_then_cancel(home, portal):
    portal.login_device("phone")
    home.service.connect()
    assert home.service.resolve_kick(False)["status"] == "cancelled"
    assert home.state["pending_kick"] is None
    posts = portal.credential_posts
    home.run(40)
    assert portal.credential_posts == posts  # 45 s cooldown
    home.run(60)
    assert portal.kick_posts == 0 and home.intent == "yielded"


def test_unanswered_prompt_expires_and_still_starts_over(home, portal):
    portal.login_device("phone")
    home.service.connect()
    home.run(200)
    assert home.state["pending_kick"] is None and home.intent == "yielded"
    assert home.service.resolve_kick(True)["ok"] and portal.sessions == {"this": TC}


def test_policy_auto_kicks(home, portal):
    home.service.update_settings({"other_device_policy": "auto"})
    portal.login_device("phone")
    result = home.service.connect()
    assert (result["ok"], result["kicked"], portal.kicks) == (True, True, 1)


def test_policy_never_then_takeover(home, portal):
    home.service.update_settings({"other_device_policy": "never"})
    portal.login_device("phone")
    result = home.service.connect()
    assert result["status"] == "other_device_connected" and "bağlı kaldı" in result["message"]
    assert portal.kick_posts == 0 and home.of("kick_prompt") == []
    assert home.service.takeover()["ok"] and portal.sessions == {"this": TC}
    assert home.state["settings"]["other_device_policy"] == "never"


@pytest.mark.parametrize("policy", ["ask", "auto", "never"])
def test_autopilot_yields_whatever_the_policy(home, portal, policy):
    home.service.update_settings({"other_device_policy": policy})
    portal.login_device("phone")
    home.run(HOUR)
    state = home.state
    assert portal.kick_posts == 0 and portal.credential_posts == 1 and home.of("kick_prompt") == []
    assert (home.intent, state["yielded_to_other_device"], state["yield_message"]) == ("yielded", True, YIELDED)
    assert state["autopilot"]["reason"] == "other_device"

    home.wifi.connected = False
    home.run(30)
    home.wifi.connected = True
    portal.logout_device("phone")
    home.run(60)
    assert portal.sessions == {"this": TC} and not home.state["yielded_to_other_device"]


def test_phone_takes_the_session_soon_after_the_login(home, portal):
    home.run(30)
    portal.login_device("phone")
    home.run(60)
    assert home.state["yield_message"] == YIELDED_SOON
    assert home.service.takeover()["ok"] and home.intent == "active"


# -- accounts


class TwoOwners(FakePortal):
    names = {TC: OWNER, TC2: "IKINCI KISI"}

    @property
    def owner(self):
        return self.names.get(self.sessions.get(self.device), "")

    @owner.setter
    def owner(self, value):
        pass


@pytest.fixture
def pair(tmp_path):
    time = Time()
    with TwoOwners(clock=time.clock, accounts={TC: PASSWORD, TC2: "ikinci"}) as portal:
        world = dorm(tmp_path, portal, time)
        first = world.add()
        second = world.add("Yedek", TC2, "ikinci", False)
        yield world, portal, first, second
        world.service.stop()
    assert portal.errors == []


def owners(world):
    return [a["last_owner_name"] for a in world.state["accounts"]]


def test_switch_account(pair):
    world, portal, first, second = pair
    world.run(30)
    assert world.service.switch_account(second)["ok"]
    state = world.state
    assert portal.sessions == {"this": TC2} and state["active_account_id"] == second
    assert owners(world) == [OWNER, "IKINCI KISI"] and len(state["quota_history"]) == 1
    assert portal.logouts == 1 and world.intent == "active"


def test_switch_stops_when_the_logout_fails(pair):
    world, portal, first, second = pair
    world.run(30)
    portal.scenario.logout_result = "ignored"
    result = world.service.switch_account(second)
    assert not result["ok"] and result["message"].startswith("Hesap değiştirilmedi")
    world.run(HOUR)
    assert world.state["active_account_id"] == first and portal.credential_posts == 1
    assert owners(world) == [OWNER, ""]


@pytest.mark.parametrize("known", [True, False])
def test_switch_over_a_strangers_session(pair, known):
    world, portal, first, second = pair
    if known:
        assert world.service.connect(second)["ok"]
    portal.names = {**portal.names, "stranger": "YABANCI"}
    portal.logout_device("this")
    portal.login_device("this", "stranger")
    world.service.refresh_now()
    assert "YABANCI" not in owners(world)
    assert world.service.switch_account(second)["ok"]
    assert portal.sessions == {"this": TC2} and "YABANCI" not in owners(world)


def test_connect_after_picking_another_account_logs_the_old_one_out(pair):
    world, portal, first, second = pair
    world.run(30)
    assert world.service.switch_account(second, False) == {"ok": True}
    world.run(HOUR)
    assert portal.sessions == {"this": TC} and owners(world) == [OWNER, ""]
    assert world.service.connect()["ok"]
    assert portal.sessions == {"this": TC2} and owners(world) == [OWNER, "IKINCI KISI"]


# -- DNS and WARP


def test_custom_dns_hides_the_portal_then_the_quota_button(home, portal):
    portal.login_device("this")
    home.dns.servers = ["1.1.1.1"]
    home.run(30)
    state = home.state
    assert state["dns_blocks_quota"] and any("Özel DNS açık" in h for h in state["portal_hints"])
    result = home.service.see_quota_disable_dns()
    assert result == {"ok": True, "message": "Özel DNS kapatıldı, kotanız okundu."}
    assert home.dns.calls == ["automatic"]
    state = home.state
    assert state["portal"]["primary"] and not state["dns_blocks_quota"] and state["overall_status"] == "connected"


def test_autopilot_looks_behind_warp(home, portal):
    home.warp.on = True
    home.run(60)
    assert portal.sessions == {"this": TC} and home.warp.on and home.warp.calls == ["disconnect", "connect"]


def test_warp_probe_backs_off_when_the_portal_is_gone(home, portal):
    home.warp.on = True
    portal.fail("503", 10**6)
    home.run(HOUR)
    assert home.warp.on and 2 <= home.warp.calls.count("disconnect") <= 14


def test_owner_label_and_secrets_never_reach_the_log(home, portal):
    home.service.update_account(home.state["accounts"][0]["id"], label="Gizli Etiket")
    home.run(60)
    portal.login_device("phone")
    home.service.connect()
    home.service.disconnect()
    text = home.service.log_path().read_text("utf-8") + str(home.service.get_logs())
    assert "Bağlan" in text or "bağlantısı" in text
    for secret in (OWNER, TC, PASSWORD, "Gizli Etiket"):
        assert secret not in text and secret.lower() not in text.lower()
