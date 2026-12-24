"""Regression tests: open sessions on a slow portal, proof of a password, the logout timer, same owner names."""

import random

import pytest

from pulse.portal.client import MSG_NOT_ACCEPTED, LoginResult, _NetworkError
from pulse.version import APP_NAME
from tests.engine.engine_fakes import LOGIN_PAGE, Time, dorm
from tests.engine.test_engine_scenarios import TC2
from tests.fakeportal import OWNER, PASSWORD, TC, FakePortal

HOUR = 3600
DROPPED = "Zamanlayıcı iptal edildi"


def titles(world):
    return [n["title"] for n in world.of("notify")]


def lose_answers(client, share):
    """This share of all requests times out, before or after the portal has seen them."""
    request, dice = client._request, random.Random(7)

    def one(*args, **kwargs):
        lost = dice.random() < share
        if lost and dice.random() < 0.5:
            raise _NetworkError(timeout=True)
        response = request(*args, **kwargs)
        if lost:
            raise _NetworkError(timeout=True)
        return response

    client._request = one


# -- an open session


@pytest.mark.parametrize("share", [0.2, 0.4, 0.6, 1.0])
@pytest.mark.parametrize("wifi_gaps", [False, True])
def test_open_session_without_quota_on_a_slow_portal_stays_quiet(home, portal, share, wifi_gaps):
    portal.scenario.packages = [("general", 32768.0, 0.0)]
    home.run(60)
    before = titles(home)
    assert portal.credential_posts == 1 and sorted(before) == [APP_NAME, "Kotanız azaldı"]
    lose_answers(home.engine.portal, share)
    for _ in range(18):
        home.run(600)
        if wifi_gaps:
            home.wifi.connected = False
            home.run(30)
            home.wifi.connected = True
    assert portal.credential_posts == 1 and titles(home) == before and home.traffic.resets == 1
    home.service.connect()  # may post, but the session was open all the time
    assert titles(home) == before and home.traffic.resets == 1


def drop_during_overload(home, portal):
    """The session ends; every page load times out and takes its time, only password POSTs get through."""
    portal.scenario.require_cookie = portal.scenario.require_viewstate = False  # accepts the direct POST
    client, times = home.engine.portal, []
    request = client._request

    def one(session, method, url, timeout, **kwargs):
        if method == "GET" and not times:
            home.time.now += sum(timeout) if isinstance(timeout, tuple) else timeout
            raise _NetworkError(timeout=True)
        if url.endswith("/j_spring_security_check"):
            times.append(home.time.now)
        return request(session, method, url, timeout, **kwargs)

    client._request = one
    portal.logout_device("this")
    return times


@pytest.mark.parametrize("how,limit", [("unattended", 40), ("click", 25)])
def test_drop_during_overload_with_quota_left_posts_soon(home, portal, how, limit):
    """The first POST must not have to wait for the status page."""
    home.run(60)
    times, start = drop_during_overload(home, portal), home.time.now
    if how == "click":
        assert home.service.connect()["ok"]
    else:
        home.run(300)
        assert titles(home) == [APP_NAME] * 2  # it really was closed
    assert times[0] - start <= limit and portal.sessions == {"this": TC} and portal.credential_posts == 2


@pytest.mark.parametrize("action", ["connect", "takeover"])
def test_a_click_posts_directly_even_if_the_quota_was_zero(home, portal, action):
    portal.scenario.packages = [("general", 32768.0, 0.0)]
    home.run(60)
    times = drop_during_overload(home, portal)
    assert getattr(home.service, action)()["ok"] and len(times) == 1


def test_probe_that_stays_captive_causes_at_most_one_post(home, portal):
    """The quota ran out after the last reading, so the session wrongly counts as ended once."""
    home.run(60)
    home.net = "captive"
    lose_answers(home.engine.portal, 0.8)
    home.run(3 * HOUR)
    assert portal.credential_posts <= 2 and len(home.of("notify")) <= 2


def test_a_session_that_really_ended_is_opened_again_and_announced(home, portal):
    home.run(60)
    lose_answers(home.engine.portal, 0.4)
    portal.logout_device("this")
    home.run(HOUR)
    assert portal.sessions == {"this": TC} and titles(home) == [APP_NAME] * 2 and home.traffic.resets == 2


# -- answers that prove the password, or at least do not reject it


def test_device_limit_proves_the_password(home, portal):
    portal.login_device("phone")
    for _ in range(8):
        home.run(60)
        assert home.state["autopilot"]["reason"] == "other_device" and home.engine._posts == 0
        home.wifi.connected = False
        home.run(30)
        home.wifi.connected = True
    assert portal.credential_posts == 8 and home.service._vault.credentials().verified is True


def test_device_limit_counts_even_if_the_login_after_the_kick_fails(home, portal, monkeypatch):
    home.service.update_settings({"other_device_policy": "auto"})
    portal.login_device("phone")
    client = home.engine.portal
    monkeypatch.setattr(client, "kick_and_login", lambda *a, **k: LoginResult("unreachable", "yok", posts=1))
    assert not home.service.connect()["ok"] and home.service._vault.credentials().verified is True


def test_another_owners_session_is_not_counted_but_proves_nothing(world):
    """An owner mismatch is no proof. A session that was open before looks the same after any password.

    It is no rejection either, so the POST is not counted. The password stays unverified, and one that is really
    wrong still stops after 6 POSTs.
    """
    account = world.add()
    world.service._vault.cache_account_info(account, "ALI")
    for _ in range(8):
        world.client.page = LOGIN_PAGE
        world.client.results.append(LoginResult("connected", "Bağlandı", "VELI", True, posts=1))
        world.run(60)
    assert world.client.count("login") == 8 and world.intent == "active" and world.engine._posts == 0
    assert world.service._vault.credentials().verified is False and titles(world) == []
    world.client.page = LOGIN_PAGE
    world.client.results.append(LoginResult("invalid_credentials", MSG_NOT_ACCEPTED, silent_rejections=2, posts=6))
    world.run(60)
    assert world.state["autopilot"]["reason"] == "not_accepted_stopped"


# -- edited while the old password logs in


@pytest.mark.parametrize("change", [{"password": "yeni"}, {"tc": TC2}, {"label": "Ad"}])
def test_password_edited_during_the_login_is_not_verified(world, change):
    account = world.add()

    def edited_meanwhile():
        world.service.update_account(account, **change)
        return LoginResult("connected", "Bağlandı", "ALI", True, posts=1)

    world.client.results.append(edited_meanwhile)
    assert world.service.connect()["ok"]
    assert world.service._vault.credentials().verified is ("label" in change)


# -- the logout timer


@pytest.mark.parametrize("gap", ["no network", "other network"])
def test_timer_survives_a_short_wifi_gap(home, portal, gap):
    home.run(30)
    home.service.set_auto_logout(1)
    home.run(50)
    if gap == "no network":
        home.wifi.connected = False
    else:
        home.wifi.ssid, home.net = "Telefon", "online"
    home.run(100)
    assert home.state["auto_logout_at"]
    home.wifi.connected, home.wifi.ssid, home.net = True, "GSBWIFI", "auto"
    home.run(120)
    assert portal.sessions == {} and home.intent == "paused_logout" and DROPPED not in titles(home)


@pytest.mark.parametrize("left_before", [False, True])
def test_timer_survives_a_slow_resume(home, portal, left_before):
    """Woken 14 minutes 50 seconds after the time; the Wi-Fi needs another 90 seconds."""
    home.run(30)
    home.service.set_auto_logout(5)
    if left_before:  # the adapter went down just before the sleep
        home.wifi.connected = False
        home.run(30)
    home.wifi.connected = False
    home.time.now = home.state["auto_logout_at"] + 890
    home.run(90)
    home.wifi.connected = True
    home.run(80)
    assert portal.sessions == {} and home.intent == "paused_logout" and DROPPED not in titles(home)


@pytest.mark.parametrize("why", ["left", "too late", "no session"])
def test_dropped_timer_is_told_to_the_user(home, portal, why):
    home.run(30)
    home.service.set_auto_logout(1)
    if why == "left":
        home.wifi.connected = False
        home.run(400)
    elif why == "too late":
        home.time.now += 8 * HOUR
        home.run(9)
    else:
        home.service.update_settings({"auto_pilot": False})
        portal.logout_device("this")
        home.run(120)
    assert home.state["auto_logout_at"] is None and titles(home).count(DROPPED) == 1
    assert home.intent == "active"


# -- two accounts, one name


def test_two_accounts_with_the_same_owner_name_both_work(tmp_path):
    time = Time()
    with FakePortal(clock=time.clock, accounts={TC: PASSWORD, TC2: "ikinci"}) as portal:
        world = dorm(tmp_path, portal, time)
        first, second = world.add(), world.add("Yedek", TC2, "ikinci", False)
        world.run(30)
        for account, tc in ((second, TC2), (first, TC), (second, TC2)):
            posts = portal.credential_posts
            assert world.service.switch_account(account)["ok"]
            assert portal.sessions == {"this": tc} and portal.credential_posts == posts + 1
            assert world.engine._session_account == account
            assert world.service.connect()["ok"] and portal.credential_posts == posts + 1
        assert [a["last_owner_name"] for a in world.state["accounts"]] == [OWNER, OWNER]
        assert all(world.service._vault.credentials(a).verified for a in (first, second))
        portal.logout_device("this")
        world.run(60)
        assert portal.sessions == {"this": TC2} and world.engine._session_account == second
        world.service.stop()
        world.service.close_log()


def test_same_name_when_the_other_account_was_only_picked(tmp_path):
    time = Time()
    with FakePortal(clock=time.clock, accounts={TC: PASSWORD, TC2: "ikinci"}) as portal:
        world = dorm(tmp_path, portal, time)
        world.add()
        second = world.add("Yedek", TC2, "ikinci", False)
        world.run(30)
        world.service.switch_account(second, False)
        portal.logout_device("this")
        world.run(60)
        assert portal.sessions == {"this": TC2}
        assert world.service.connect()["ok"] and world.engine._session_account == second
        world.service.stop()
        world.service.close_log()
