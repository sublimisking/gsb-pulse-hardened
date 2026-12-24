"""The real worker and ticker threads, in real time."""

import threading
import time

import pytest

from pulse.portal.client import LoginResult
from tests.engine.engine_fakes import DormClient, Time, World, page
from tests.fakeportal import FakePortal


def wait_for(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def live(tmp_path):
    world = World(tmp_path, inline=False)
    yield world
    world.service.stop()
    assert not world.engine.running()
    world.service.close_log()


def test_a_click_does_not_wait_for_a_slow_check(live):
    live.add()
    live.service.update_settings({"auto_pilot": False})
    entered, release = threading.Event(), threading.Event()
    answer = live.probes.answer

    def slow():
        if threading.current_thread().name == "pulse-check":
            entered.set()
            release.wait(10)
        return answer()

    live.probes.answer = slow
    live.service.start()
    assert entered.wait(5)
    start = time.monotonic()
    assert live.service.connect()["ok"]
    assert time.monotonic() - start < 1.0
    release.set()
    wait_for(lambda: not live.engine._checking)
    assert live.state["overall_status"] == "connected"


def test_a_click_stops_an_unattended_login_and_a_second_click_is_busy(live):
    live.add()
    entered = threading.Event()

    def unattended():
        entered.set()
        assert live.engine._interrupt.wait(5)
        return LoginResult("cancelled", "Giriş iptal edildi.")

    second = []

    def clicked():
        second.append(live.service.connect())
        return LoginResult("connected", "Bağlandı", "Ali", True)

    live.client.results.extend([unattended, clicked])
    live.service.start()
    assert entered.wait(5)
    assert live.service.connect()["ok"]
    assert second[0]["status"] == "busy"


def test_a_dead_worker_is_replaced_and_keeps_the_timer(live):
    live.service.start()
    wait_for(lambda: live.state["autopilot"]["alive"])
    at = live.service.set_auto_logout(30)["auto_logout_at"]

    def die():
        raise SystemExit

    assert live.engine.call(die)["status"] == "error"
    wait_for(lambda: not live.engine.running())
    assert live.state["autopilot"]["alive"] is False
    wait_for(lambda: live.state["autopilot"]["alive"])
    assert live.state["auto_logout_at"] == at and not live.engine.busy


def test_bandwidth_only_while_visible(live):
    live.service.set_ui_visible(False)
    live.service.start()
    time.sleep(1.3)
    assert live.of("bandwidth") == []
    live.service.set_ui_visible(True)
    wait_for(lambda: live.of("bandwidth"))


def test_stop_without_start(tmp_path):
    world = World(tmp_path)
    world.service.stop()
    world.service.stop()
    assert world.service.connect()["message"] == "Uygulama kapanıyor."


def test_stop_during_a_login(tmp_path):
    """No hang, no logout, WARP back, the waiting click answered, nothing sent afterwards."""
    with FakePortal() as portal:
        real = Time()
        world = World(tmp_path, lambda w: DormClient(portal, real, lambda: w.warp.on), inline=False)
        world.add()
        world.service.update_settings({"auto_pilot": False})
        world.warp.on = True
        portal.scenario.hang_seconds = 5
        portal.fail("timeout", 1000)
        world.service.start()
        answers = []
        click = threading.Thread(target=lambda: answers.append(world.service.connect()))
        wait_for(lambda: not world.engine._checking and world.state["warp"]["connected"])
        click.start()
        wait_for(lambda: portal.requests_to("/login.html"))
        start = time.monotonic()
        world.service.stop()
        assert time.monotonic() - start < 5
        click.join(2)
        assert answers and answers[0]["ok"] is False
        assert world.warp.on and portal.logout_posts == 0 and portal.credential_posts == 0
        events = len(world.events)
        wait_for(lambda: not world.engine.running())
        assert len(world.events) == events


def test_stop_with_a_stuck_worker_still_restores_warp(tmp_path):
    world = World(tmp_path, inline=False)
    world.add()
    world.warp.on = True
    stuck, release = threading.Event(), threading.Event()

    def hang():
        stuck.set()
        release.wait(20)
        return LoginResult("cancelled", "x")

    world.client.page = page()
    world.client.results.append(hang)
    world.service.start()
    click = threading.Thread(target=world.service.connect)
    click.start()
    assert stuck.wait(5) and not world.warp.on
    start = time.monotonic()
    world.service.stop()
    assert time.monotonic() - start < 5 and world.warp.on
    click.join(2)
    assert not click.is_alive()
    release.set()
    wait_for(lambda: not world.engine.running())
    assert world.warp.calls == ["disconnect", "connect"]
