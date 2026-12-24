"""The intent table and the unattended-login rule, as data."""

from dataclasses import replace

import pytest

from pulse.intent import Event, Intent, State, autopilot_action, pause_reason, transition
from pulse.portal.parsing import PortalStatus
from pulse.snapshot import Facts
from pulse.store import settings as settings_table

A, P, Y, R, C, S = State.ACTIVE, State.PAUSED_LOGOUT, State.YIELDED, State.REJECTED, State.COOLDOWN, State.SURVEY


@pytest.mark.parametrize("event,after", [
    #                          A  P  Y  R  C  S
    (Event.USER_CONNECT,      (A, A, A, A, A, A)),
    (Event.LOGGED_IN,         (A, A, A, A, A, A)),
    (Event.LOGOUT,            (P, P, P, R, P, P)),
    (Event.OTHER_DEVICE,      (Y, P, Y, R, Y, Y)),
    (Event.PASSWORD_REJECTED, (R, R, R, R, R, R)),
    (Event.FAILED,            (C, P, Y, R, C, C)),
    (Event.WIFI_REJOINED,     (A, A, A, R, C, S)),
    (Event.ACCOUNT_CHANGED,   (A, P, Y, A, C, A)),
    (Event.SURVEY,            (S, P, Y, R, S, S)),
    (Event.SURVEY_DONE,       (A, P, Y, R, C, A)),
])
def test_every_transition(event, after):
    assert tuple(transition(Intent(s), event, 0.0).state for s in (A, P, Y, R, C, S)) == after


@pytest.mark.parametrize("reason,seconds", [
    ("ssl_error", 300), ("captcha_required", 180), ("other_device_connected", 60), ("kick_cancelled", 45),
    ("unreachable", 30), ("error", 30), ("unverified_1", 600), ("unverified_2", 1800),
    ("overload_1", 120), ("overload_2", 300), ("overload_3", 600), ("many_posts", 1800),
    ("many_posts_recent", 600),
])
def test_cooldown_lengths(reason, seconds):
    intent = transition(Intent(), Event.FAILED, 1000.0, reason=reason)
    assert not intent.allows(1000.0 + seconds - 1) and intent.allows(1000.0 + seconds)


def test_a_running_cooldown_is_not_shortened():
    wait = transition(Intent(), Event.FAILED, 0.0, reason="unverified_1", message="bekle")
    assert transition(wait, Event.FAILED, 10.0, reason="kick_cancelled") == wait
    assert transition(wait, Event.FAILED, 601.0).until == 631.0


def test_logout_and_wifi_rejoin_do_not_end_a_posting_wait():
    wait = transition(Intent(), Event.FAILED, 0.0, reason="unverified_1", message="bekle")
    paused = transition(transition(wait, Event.LOGOUT, 5.0), Event.LOGOUT, 6.0)
    assert paused.state is P and transition(paused, Event.WIFI_REJOINED, 20.0) == wait
    assert transition(paused, Event.WIFI_REJOINED, 601.0) == Intent()
    edited = transition(paused, Event.ACCOUNT_CHANGED, 20.0)
    assert edited.state is P and transition(edited, Event.WIFI_REJOINED, 21.0) == Intent()
    assert transition(wait, Event.ACCOUNT_CHANGED, 20.0) == Intent()


def survey(intent, now, reason=""):
    return transition(intent, Event.SURVEY, now, reason=reason)


def test_a_survey_does_not_shorten_a_running_wait():
    wait = transition(Intent(), Event.FAILED, 0.0, reason="unverified_2", message="bekle")
    for reason in ("", "survey_1"):
        assert transition(survey(wait, 10.0, reason), Event.SURVEY_DONE, 20.0) == wait
    assert transition(survey(wait, 10.0), Event.SURVEY_DONE, 1801.0) == Intent()


@pytest.mark.parametrize("reason,seconds", [("survey_1", 600), ("survey_2", 1800), ("survey_3", 7200)])
def test_wait_after_a_survey_answered_the_password(reason, seconds):
    waiting = survey(Intent(), 0.0, reason)
    done = transition(waiting, Event.SURVEY_DONE, 1.0)
    assert done.state is C and pause_reason(done) == pause_reason(waiting) == "survey_required"
    assert not done.allows(seconds - 1) and done.allows(seconds)
    assert transition(waiting, Event.SURVEY_DONE, 1.0, reason="open") == Intent()
    assert transition(done, Event.SURVEY_DONE, 1.0, reason="open") == Intent()
    assert transition(done, Event.ACCOUNT_CHANGED, 1.0) == Intent()
    seen = transition(survey(waiting, 5.0), Event.SURVEY_DONE, 6.0)  # the status page showed it as well
    assert (seen == Intent()) == (reason == "survey_1")


def test_a_survey_nobody_sees_any_more_ends_when_its_wait_is_due():
    seen = survey(survey(Intent(), 0.0), 500.0)
    assert not seen.allows(1099.0) and seen.allows(1100.0)
    assert not survey(Intent(), 0.0, "survey_3").allows(7199.0) and survey(Intent(), 0.0, "survey_3").allows(7200.0)
    assert transition(seen, Event.FAILED, 510.0) == seen  # not shortened by another failure
    assert not survey(Intent(), 0.0, "survey_stop").allows(1e12)


@pytest.mark.parametrize("state", [P, Y, R])
def test_time_alone_ends_only_a_cooldown(state):
    assert not Intent(state).allows(1e12)


SETTINGS = settings_table.defaults()
LOGIN = PortalStatus(True, False, login_page=True)


def facts(ssid="GSBWIFI", net="captive", portal=LOGIN, connected=True, warp="disconnected"):
    base = Facts()
    return replace(
        base, wifi={**base.wifi, "connected": connected, "ssid": ssid},
        internet={**base.internet, "online": net == "online", "captive_portal": net == "captive"},
        portal=portal, warp={**base.warp, "state": warp},
    )


@pytest.mark.parametrize("given,action", [
    (facts(), "login"),
    (facts(net="offline"), "login"),
    (facts(ssid="KYK-Yurt"), "login"),
    (facts(ssid=""), "login"),  # no location permission
    (facts(connected=False, ssid=""), "login"),  # wired
    (facts(ssid="Kafe"), None),
    (facts(net="online"), None),
    (facts(portal=PortalStatus(True, True)), None),
    (facts(portal=PortalStatus(True, False)), "login"),  # overloaded: captive on a GSB name is enough
    (facts(portal=PortalStatus(True, False, survey=True)), None),
    (facts(portal=PortalStatus(False, False)), "login"),
    (facts(portal=PortalStatus(False, False), net="offline"), None),
    (facts(portal=PortalStatus(True, False), net="offline"), None),
    (facts(portal=PortalStatus(False, False), ssid=""), None),  # unknown name: the login page is needed
    (facts(portal=PortalStatus(True, False), connected=False, ssid=""), None),
    (facts(portal=PortalStatus(False, False), ssid="Kafe"), None),
    (facts(portal=PortalStatus(False, False), warp="connected"), "probe"),
    (facts(portal=PortalStatus(False, False), warp="connected", ssid="Kafe"), None),
    (facts(portal=PortalStatus(False, False), warp="connected", ssid=""), None),
])
def test_unattended_login_rule(given, action):
    assert autopilot_action(SETTINGS, given) == action
    assert autopilot_action({**SETTINGS, "auto_pilot": False}, given) is None


DEAD = PortalStatus(False, False)


@pytest.mark.parametrize("given,action", [
    (facts(connected=False, ssid="", net="offline", portal=DEAD), "wifi"),
    (facts(ssid="Ev", net="offline", portal=DEAD), "wifi"),
    (facts(ssid="Kafe", net="captive", portal=DEAD), None),
    (facts(ssid="Ev", net="online", portal=DEAD), None),
    (facts(ssid="GSBWIFI", net="offline", portal=DEAD), None),
])
def test_wifi_switch_rule(given, action):
    assert autopilot_action({**SETTINGS, "auto_switch_wifi": True}, given) == action
    assert autopilot_action(SETTINGS, given) is None
