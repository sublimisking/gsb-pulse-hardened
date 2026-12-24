"""The intent table and the unattended-login rule, as data."""

from dataclasses import replace

import pytest

from pulse.intent import Event, Intent, State, autopilot_action, transition
from pulse.portal.parsing import PortalStatus
from pulse.snapshot import Facts
from pulse.store import settings as settings_table

A, P, Y, R, C = State.ACTIVE, State.PAUSED_LOGOUT, State.YIELDED, State.REJECTED, State.COOLDOWN


@pytest.mark.parametrize("event,after", [
    #                          A  P  Y  R  C
    (Event.USER_CONNECT,      (A, A, A, A, A)),
    (Event.LOGGED_IN,         (A, A, A, A, A)),
    (Event.LOGOUT,            (P, P, P, R, P)),
    (Event.OTHER_DEVICE,      (Y, P, Y, R, Y)),
    (Event.PASSWORD_REJECTED, (R, R, R, R, R)),
    (Event.FAILED,            (C, P, Y, R, C)),
    (Event.WIFI_REJOINED,     (A, A, A, R, C)),
    (Event.ACCOUNT_CHANGED,   (A, P, Y, A, C)),
])
def test_every_transition(event, after):
    assert tuple(transition(Intent(s), event, 0.0).state for s in (A, P, Y, R, C)) == after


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
