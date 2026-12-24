"""Regression tests: overload, account binding, crash logging, account deletion, logout ordering, hung checks."""

import threading

import pytest

from pulse.portal.client import LoginResult, _NetworkError
from pulse.portal.parsing import PortalStatus
from tests.engine.engine_fakes import LOGIN_PAGE, UNREACHABLE, World, page
from tests.engine.test_engine_scenarios import TC2, pair  # noqa: F401
from tests.engine.test_engine_threads import live, wait_for  # noqa: F401
from tests.fakeportal import OWNER, PASSWORD, TC

HOUR = 3600
CHECK = "/j_spring_security_check"


def overload(client, variant):
    """`page`: the page after every password POST fails. `answer`: the answer to every POST is lost."""
    request, after_post = client._request, []

    def one_request(session, method, url, *args, **kwargs):
        if after_post:
            after_post.clear()
            raise _NetworkError
        response = request(session, method, url, *args, **kwargs)
        if url.endswith(CHECK):
            if variant == "answer":
                raise _NetworkError(timeout=True)
            after_post.extend([1] if variant == "page" else [])
        return response

    client._request = one_request


@pytest.mark.parametrize("verified,variant,low,high", [
    (False, "silent", 6, 6), (False, "page", 6, 6), (False, "answer", 6, 6),
    (True, "silent", 30, 40), (True, "page", 41, 144), (True, "answer", 41, 144),  # 6 per run, 10 min apart (item 1)
])
def test_wrong_password_on_an_overloaded_portal_for_3_hours(home, portal, verified, variant, low, high):
    if verified:
        assert home.service.connect()["ok"]
        portal.logout_device("this")
    before = portal.credential_posts
    portal.scenario.wrong_password = "silent"
    portal.accounts[TC] = "baska"
    overload(home.engine.portal, variant)
    home.run(3 * HOUR)
    posts = portal.credential_posts - before
    print(f"verified={verified} {variant}: {posts}")
    assert low <= posts <= high
    assert (home.intent == "rejected") == (not verified)


@pytest.mark.parametrize("variant", ["redirect", "page"])
def test_explicit_rejection_of_a_proven_password_is_one_post(home, portal, variant):
    assert home.service.connect()["ok"]
    portal.logout_device("this")
    portal.scenario.wrong_password, portal.accounts[TC] = variant, "baska"
    home.run(3 * HOUR)
    assert portal.credential_posts == 2 and home.intent == "rejected"


def test_password_is_marked_verified_only_by_its_own_login(world):
    account = world.add()
    world.client.page = page()
    world.service.connect()
    world.client.results.append(LoginResult("already_connected", "zaten", "TEST KULLANICI"))
    world.service.connect()
    world.client.page = LOGIN_PAGE
    assert world.service._vault.credentials(account).verified is True  # the first one answered "connected"
    world.service.update_account(account, password="yeni")
    world.client.results.append(LoginResult("already_connected", "zaten", "TEST KULLANICI"))
    world.service.connect()
    assert world.service._vault.credentials(account).verified is False


# -- starting under load


def test_login_starts_although_the_status_page_never_answers(home, portal):
    portal.fail("503", 10**6, path="/")
    home.run(60)
    assert portal.sessions == {"this": TC}


@pytest.mark.parametrize("hide", ["denied", "wired"])
def test_unknown_network_still_needs_the_login_page(home, portal, hide):
    if hide == "denied":
        home.wifi.denied = True
    else:
        home.wifi.connected = False
        home.engine.portal._blocked = lambda: False
        home.net = "captive"
    portal.fail("503", 10**6, path="/")
    home.run(HOUR)
    assert portal.credential_posts == 0
    portal._failures.clear()
    home.run(60)
    assert portal.sessions == {"this": TC}


def test_flaky_status_reads_of_an_open_session_are_not_announced(world):
    world.add()
    world.net = "captive"
    world.client.page = page()
    world.run(30)
    world.client.page = UNREACHABLE
    world.client.results.extend([LoginResult("already_connected", "zaten")] * 1000)
    world.run(HOUR)
    assert world.client.count("login") > 1 and world.of("notify") == [] and world.traffic.resets == 0


# -- whose session is it


def test_switch_with_a_missed_status_read(pair):  # noqa: F811
    world, portal, first, second = pair
    world.run(30)
    portal.fail("503", 4)
    world.service.refresh_now()
    assert not world.state["portal"]["authenticated"]
    portal._failures.clear()
    assert world.service.switch_account(second)["ok"]
    assert portal.logouts == 1 and portal.sessions == {"this": TC2}
    assert [a["last_owner_name"] for a in world.state["accounts"]] == [OWNER, "IKINCI KISI"]


def two_accounts(world):
    first = world.add()
    second = world.add("Yedek", TC2, "x", False)
    world.client.results.append(LoginResult("connected", "Bağlandı", "ALI", True, posts=1))
    assert world.service.connect(first)["ok"]
    return first, second


def names(world):
    return [a["last_owner_name"] for a in world.state["accounts"]]


def shows(owner, status="connected"):
    return LoginResult(status, "Bağlandı", owner, True, posts=1)


def test_connected_that_shows_the_old_owner_is_retried_after_a_logout(world):
    first, second = two_accounts(world)
    world.client.page = LOGIN_PAGE
    world.service.refresh_now()
    world.client.results.extend([shows("ALI"), shows("VELI")])
    assert world.service.switch_account(second)["ok"]
    assert world.client.count("logout") == 1 and names(world) == ["ALI", "VELI"]


@pytest.mark.parametrize("closes", [True, False])
def test_same_owner_name_is_accepted_only_after_a_confirmed_logout(world, closes):
    """Once the old session is closed, only our password can have opened the new one, whatever name it shows."""
    from pulse.portal.client import LogoutResult
    first, second = two_accounts(world)
    world.client.page = LOGIN_PAGE
    world.service.refresh_now()
    world.client.results.extend([shows("ALI"), shows("ALI")])
    world.client.logouts.append(LogoutResult(closes, "durum"))
    result = world.service.switch_account(second)
    assert result["ok"] is closes and ("başka bir hesabın oturumu" in result["message"]) is not closes
    assert names(world) == ["ALI", "ALI" if closes else ""]
    assert world.service._vault.credentials(second).verified is closes


def test_unattended_login_never_books_a_strange_session(world):
    first, second = two_accounts(world)
    world.client.page = LOGIN_PAGE
    world.service.switch_account(second, False)
    world.client.results.append(shows("ALI"))
    world.run(60)
    assert names(world) == ["ALI", ""] and world.client.count("logout") == 0
    assert world.service._vault.credentials(second).verified is False


def test_changed_tc_replaces_the_known_owner(world):
    account = world.add()
    world.client.results.append(shows("ALI"))
    world.service.connect()
    world.service.update_account(account, tc=TC2, password="x")
    world.client.page = LOGIN_PAGE
    world.client.results.extend([shows("VELI"), shows("VELI")])
    assert world.service.connect()["ok"] and names(world) == ["VELI"]


def test_only_account_gets_the_open_session(world):
    world.add()
    world.client.page = page("AYSE")
    world.service.refresh_now()
    state = world.state
    assert names(world) == ["AYSE"] and len(state["quota_history"]) == 1
    assert state["accounts"][0]["last_remaining_mb"] == 20000.0


@pytest.mark.parametrize("other_known,seen,expected", [
    (True, "AYSE", ["AYSE", "ALI"]),  # matches nobody and nobody else lacks a name
    (True, "ALI", ["", "ALI"]),
    (False, "AYSE", ["", ""]),  # could be either one
])
def test_second_nameless_account(world, other_known, seen, expected):
    active, other = world.add(), world.add("Yedek", TC2, "x", False)
    if other_known:
        world.service._vault.cache_account_info(other, "ALI")
    world.client.page = page(seen)
    world.service.refresh_now()
    assert names(world) == expected


def test_a_known_single_account_does_not_take_a_strangers_session(world):
    account = world.add()
    world.service._vault.cache_account_info(account, "ALI")
    world.client.page = page("AYSE")
    world.service.refresh_now()
    assert names(world) == ["ALI"] and world.state["quota_history"] == []


# -- logout timer


@pytest.mark.parametrize("away", ["other network", "no network"])
def test_leaving_the_dorm_before_the_timer_fires(home, portal, away):
    home.run(30)
    home.service.set_auto_logout(30)
    home.run(600)
    if away == "other network":
        home.wifi.ssid, home.net = "Ev", "online"
    else:
        home.wifi.connected = False
    portal.logout_device("this")
    home.run(8 * HOUR, step=9)
    assert home.state["auto_logout_at"] is None and home.intent == "active"
    assert any("iptal edildi" in e["message"] for e in home.service.get_logs())
    home.wifi.connected, home.wifi.ssid, home.net = True, "GSBWIFI", "auto"
    home.run(120)
    assert portal.sessions == {"this": TC}


@pytest.mark.parametrize("asleep,logged_out", [(8 * HOUR, False), (600, True)])
def test_timer_that_ran_out_during_sleep(home, portal, asleep, logged_out):
    home.run(30)
    home.service.set_auto_logout(5)
    home.time.now += asleep
    home.run(120)
    assert home.state["auto_logout_at"] is None
    assert (portal.sessions == {}) == logged_out
    assert home.intent == ("paused_logout" if logged_out else "active")


def test_timer_is_given_up_after_15_minutes_without_a_pause(home, portal):
    home.run(30)
    portal.scenario.logout_result = "ignored"
    home.service.set_auto_logout(1)
    home.run(20 * 60)
    assert home.state["auto_logout_at"] is None and home.intent == "active" and portal.sessions


def test_timer_without_a_session_does_not_pause(home, portal):
    home.run(30)
    home.service.update_settings({"auto_pilot": False})
    portal.logout_device("this")
    home.service.set_auto_logout(1)
    home.run(120)
    assert home.state["auto_logout_at"] is None and home.intent == "active"


# -- log


def test_the_log_explains_a_failed_evening(home, portal):
    portal.fail("503", 3, path="/login.html")
    portal.fail("reset", 1, path=CHECK)
    home.service.connect()
    lines = [e["message"] for e in home.service.get_logs()]
    assert "Giriş yapılıyor (1/6. deneme)…" in lines and any(line.startswith("1/6. deneme olmadı") for line in lines)
    assert not any("Portal kapısı" in line or "HTTP 503" in line for line in lines)  # the file only
    text = home.service.log_path().read_text("utf-8")
    assert "Kimlik doğrulama gönderiliyor" in text and "HTTP 503" in text and TC not in text and PASSWORD not in text and OWNER not in text


def test_crash_after_stop_is_still_written(tmp_path):
    import logging
    world = World(tmp_path)
    world.service.stop()
    logging.getLogger("pulse.host").critical("Uygulama çöktü")
    world.service.close_log()
    assert "Uygulama çöktü" in world.service.log_path().read_text("utf-8")


def test_configured_target_is_passed_to_every_join(world):
    world.add()
    world.service.update_settings({"target_ssid": "YurtAgi", "auto_switch_wifi": True})
    world.wifi.ssid, world.client.page = "Ev", UNREACHABLE
    world.wifi.aps = [{"ssid": "YurtAgi", "bssid": "aa:bb:cc:dd:ee:07"}]
    world.service.connect()
    world.service.connect_wifi("Baska")
    world.service.connect_modem("Baska", "aa:bb:cc:dd:ee:07", True)
    world.wifi.ssid = "Ev"
    world.client.page = UNREACHABLE
    world.service.connect()
    assert world.wifi.targets == ["YurtAgi"] * 4
    assert world.wifi.calls[-1] == ("connect_ap", "YurtAgi", "aa:bb:cc:dd:ee:07")


@pytest.mark.parametrize("broken", ["backup", "config"])
def test_failed_delete_keeps_the_account(world, monkeypatch, broken):
    account = world.add()
    vault = world.service._vault

    def fail(*args, **kwargs):
        raise PermissionError("kilitli")

    with monkeypatch.context() as locked:
        if broken == "backup":
            locked.setattr(type(vault.backup_path), "unlink", fail)
        else:
            locked.setattr(vault, "_write_json", fail)
        result = world.service.delete_account(account)
        assert result["ok"] is False and "silinemedi" in result["message"]
    state = world.state
    assert [a["id"] for a in state["accounts"]] == [account] and state["active_account_id"] == account
    assert account in vault.config_path.read_text("utf-8")
    assert world.service.delete_account(account) == {"ok": True} and world.state["accounts"] == []


# -- commands, Wi-Fi readings, hung checks


def test_logout_waits_for_a_running_operation_once(live):  # noqa: F811
    live.add()
    live.service.update_settings({"auto_pilot": False})
    entered, release = threading.Event(), threading.Event()

    def slow():
        entered.set()
        release.wait(5)
        return LoginResult("connected", "Bağlandı", "ALI", True)

    live.client.results.append(slow)
    live.service.start()
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(live.service.connect()))]
    threads += [threading.Thread(target=lambda: answers.append(live.service.disconnect())) for _ in range(2)]
    threads[0].start()
    assert entered.wait(5)
    threads[1].start()
    wait_for(lambda: live.engine._after)
    threads[2].start()
    assert live.service.toggle_warp()["status"] == "busy"
    release.set()
    for thread in threads:
        thread.join(5)
    assert len(answers) == 3 and all(a["ok"] for a in answers)
    assert live.client.count("logout") == 1 or live.client.calls[-1] == "logout"
    assert live.intent == "paused_logout"


def test_logout_interrupts_an_unattended_login(live):  # noqa: F811
    live.add()
    entered = threading.Event()

    def unattended():
        entered.set()
        assert live.engine._interrupt.wait(5)
        return LoginResult("cancelled", "iptal")

    live.client.results.append(unattended)
    live.service.start()
    assert entered.wait(5)
    assert live.service.disconnect()["ok"] and live.intent == "paused_logout"


def test_waiting_logout_is_answered_at_shutdown(live):  # noqa: F811
    live.add()
    entered = threading.Event()

    def stuck():
        entered.set()
        live.engine._interrupt.wait(5)
        return LoginResult("cancelled", "iptal")

    live.service.update_settings({"auto_pilot": False})
    live.client.results.append(stuck)
    live.service.start()
    answers = []
    threading.Thread(target=live.service.connect).start()
    assert entered.wait(5)
    waiting = threading.Thread(target=lambda: answers.append(live.service.disconnect()))
    waiting.start()
    wait_for(lambda: live.engine._after)
    live.service.stop()
    waiting.join(3)
    assert answers[0]["ok"] is False and live.client.count("logout") == 0


def readings(world, count):
    """The next `count` Wi-Fi readings fail."""
    status, left = world.wifi.status, [None] * count

    def one():
        if left:
            left.pop()
            return {**status(), "connected": False, "ssid": "", "bssid": "", "state": "disconnected"}
        return status()

    world.wifi.status = one


@pytest.mark.parametrize("failed,rejoined", [(1, False), (2, True)])
def test_one_failed_wifi_reading_is_not_a_rejoin(world, failed, rejoined):
    world.add()
    world.run(30)
    world.service.disconnect()
    world.run(30)
    readings(world, failed)
    world.run(200)
    assert (world.client.count("login") == 2) == rejoined


def test_one_reading_is_enough_when_nothing_answers(world):
    world.add()
    world.run(30)
    world.service.disconnect()
    readings(world, 1)
    world.net = "offline"
    world.run(30)
    world.net = "auto"
    world.run(60)
    assert world.client.count("login") == 2


def test_a_hung_check_is_replaced(tmp_path, monkeypatch):
    world = World(tmp_path, spawn=lambda work: pending.append(work))
    pending = []
    monkeypatch.setattr(world.engine, "running", lambda: True)
    world.add()
    world.engine.step()
    hung = pending.pop()  # never comes back in time
    world.run(80)
    assert world.engine.alive() and not pending
    world.run(20)
    assert not world.state["autopilot"]["alive"]
    world.run(60)
    assert len(pending) == 1  # a second one was started
    world.client.page = page()
    pending.pop()()
    assert world.state["autopilot"]["alive"] and world.state["portal"]["authenticated"]
    world.client.page = PortalStatus(True, False, login_page=True)
    hung()  # late and without effect: neither its facts nor the "running" mark
    assert world.engine._checking is False
    world.run(9)
    world.service.stop()
    world.service.close_log()


def test_a_check_hanging_inside_a_read_reports_nothing(tmp_path):
    world = World(tmp_path)
    world.add()
    world.client.page = page()

    def replaced_meanwhile():
        with world.engine._lock:
            world.engine._generation += 1
        world.engine._check_token = object()
        return LOGIN_PAGE

    world.engine.look(portal=True)
    world.client.page = replaced_meanwhile
    world.engine._next_check = float("-inf")
    world.engine._check_step()
    assert world.state["portal"]["authenticated"]
    world.service.stop()
    world.service.close_log()


