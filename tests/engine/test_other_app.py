"""While the original GSB Pulse runs, nothing unattended logs in here."""

from pulse.monitor import OTHER_APP


def test_no_unattended_login_while_the_original_runs(home, portal):
    home.other_app = True
    home.run(600)
    assert portal.credential_posts == 0 and portal.sessions == {}
    state = home.state
    assert state["other_app_running"] and state["autopilot"]["reason"] == "other_app" and state["yield_message"] == OTHER_APP
    assert [n["message"] for n in home.of("notify")] == [OTHER_APP]  # told once

    home.other_app = False
    home.engine.pulse()  # the ticker notices it
    assert not home.state["other_app_running"] and home.state["autopilot"]["reason"] == ""
    home.run(60)
    assert portal.credential_posts == 1 and "this" in portal.sessions


def test_original_started_later_stops_the_next_unattended_login(home, portal):
    home.run(60)
    assert "this" in portal.sessions
    home.other_app = True
    portal.sessions.clear()
    home.run(600)
    assert portal.credential_posts == 1


def test_a_click_still_connects(home, portal):
    home.other_app = True
    home.run(30)
    assert home.service.connect()["ok"] and "this" in portal.sessions
    assert home.state["other_app_running"] and home.state["autopilot"]["reason"] == ""


def test_own_reason_to_wait_is_not_hidden(home):
    home.other_app = True
    home.run(30)
    home.service.disconnect()
    assert home.state["autopilot"]["reason"] == "logout"
