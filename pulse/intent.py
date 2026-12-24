"""What Auto-Pilot wants to do, as one value and one table."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any

from pulse.snapshot import Facts
from pulse.system.wifi import is_gsb_ssid

LOGIN_GAP_SECONDS = 25.0


class State(StrEnum):
    ACTIVE = "active"
    PAUSED_LOGOUT = "paused_logout"
    YIELDED = "yielded"
    REJECTED = "rejected"
    COOLDOWN = "cooldown"
    SURVEY = "survey"


class Event(StrEnum):
    USER_CONNECT = "user_connect"
    LOGGED_IN = "logged_in"
    LOGOUT = "logout"
    OTHER_DEVICE = "other_device"
    PASSWORD_REJECTED = "password_rejected"
    FAILED = "failed"
    WIFI_REJOINED = "wifi_rejoined"
    ACCOUNT_CHANGED = "account_changed"
    SURVEY = "survey"  # the portal wants a survey first
    SURVEY_DONE = "survey_done"  # the login form or an open session was seen


_S = State
# event -> {state before: state after}; a state that is not listed does not change
TRANSITIONS: dict[Event, dict[State, State]] = {
    Event.USER_CONNECT: dict.fromkeys(State, _S.ACTIVE),
    Event.LOGGED_IN: dict.fromkeys(State, _S.ACTIVE),
    # A rejected password stays rejected: a Wi-Fi rejoin must not post it again.
    Event.LOGOUT: dict.fromkeys((_S.ACTIVE, _S.YIELDED, _S.COOLDOWN, _S.PAUSED_LOGOUT, _S.SURVEY), _S.PAUSED_LOGOUT),
    Event.OTHER_DEVICE: dict.fromkeys((_S.ACTIVE, _S.COOLDOWN, _S.SURVEY), _S.YIELDED),
    Event.PASSWORD_REJECTED: dict.fromkeys(State, _S.REJECTED),
    Event.FAILED: dict.fromkeys((_S.ACTIVE, _S.COOLDOWN, _S.SURVEY), _S.COOLDOWN),
    Event.WIFI_REJOINED: dict.fromkeys((_S.PAUSED_LOGOUT, _S.YIELDED), _S.ACTIVE),
    Event.ACCOUNT_CHANGED: dict.fromkeys((_S.REJECTED, _S.SURVEY), _S.ACTIVE),
    Event.SURVEY: dict.fromkeys((_S.ACTIVE, _S.COOLDOWN, _S.SURVEY), _S.SURVEY),
    Event.SURVEY_DONE: {_S.SURVEY: _S.ACTIVE},
}

COOLDOWN_SECONDS = {
    "ssl_error": 300.0,
    "captcha_required": 180.0,
    "other_device_connected": 60.0,
    "kick_cancelled": 45.0,
}
POST_WAITS = {  # after a password POST without success
    "unverified_1": 600.0,
    "unverified_2": 1800.0,
    "overload_1": 120.0,
    "overload_2": 300.0,
    "overload_3": 600.0,
    "many_posts": 1800.0,
    "many_posts_recent": 600.0,  # the password still worked within the last day
}
SURVEY_WAITS = {  # before the password is sent again after a survey answered it
    "survey_1": 600.0,  # void once the status page shows the survey too: then its end can be seen there
    "survey_2": 1800.0,
    "survey_3": 7200.0,
    "survey_stop": float("inf"),  # a password that was never accepted: only the user or an open session goes on
}
SURVEY_SILENT_SECONDS = 600.0  # not seen for this long: the status page can no longer tell, a login may
SURVEY_REASON = "survey_required"
DEFAULT_COOLDOWN = 30.0


@dataclass(frozen=True)
class Intent:
    state: State = State.ACTIVE
    until: float = 0.0
    message: str = ""
    reason: str = ""
    waiting: Intent | None = None  # the cooldown a logout interrupted; a Wi-Fi rejoin goes back to it

    def allows(self, now: float) -> bool:
        return self.state is State.ACTIVE or (self.state in (State.COOLDOWN, State.SURVEY) and now >= self.until)


def transition(intent: Intent, event: Event, now: float, *, reason: str = "", message: str = "") -> Intent:
    """`reason`: what decides the cooldown length, or why it was rejected. A running cooldown is never shortened.

    For SURVEY: one of `SURVEY_WAITS` after a password POST, "" if a page showed it before one.
    For SURVEY_DONE: "open" if a session was seen.
    """
    if event is Event.ACCOUNT_CHANGED:
        if intent.reason in POST_WAITS or intent.reason in SURVEY_WAITS:
            return Intent()
        intent = replace(intent, waiting=None)
    if event is Event.SURVEY or event is Event.SURVEY_DONE:
        return _survey(intent, event, now, reason, message)
    if event is Event.WIFI_REJOINED and intent.waiting and not intent.waiting.allows(now):
        return intent.waiting
    target = TRANSITIONS[event].get(intent.state)
    if target is None:
        return intent
    if target is State.COOLDOWN:
        until = now + {**COOLDOWN_SECONDS, **POST_WAITS}.get(reason, DEFAULT_COOLDOWN)
        return intent if intent.until > until else Intent(target, until, message, reason)
    waiting = None
    if event is Event.LOGOUT:
        waiting = intent if intent.state is State.COOLDOWN else intent.waiting
    return Intent(target, message=message, reason=reason, waiting=waiting)


def _survey(intent: Intent, event: Event, now: float, reason: str, message: str) -> Intent:
    """A wait that was running goes on behind the survey and holds the login back after it."""
    wait = intent if intent.state is State.COOLDOWN else intent.waiting
    if event is Event.SURVEY_DONE and reason == "open" and wait and wait.reason in SURVEY_WAITS:
        wait = None
        if intent.state is State.COOLDOWN:
            return Intent()
    target = TRANSITIONS[event].get(intent.state)
    if target is None:
        return intent
    if event is Event.SURVEY_DONE:
        return wait if wait and not wait.allows(now) else Intent(target)
    if reason:
        gate = Intent(State.COOLDOWN, now + SURVEY_WAITS[reason], message, reason)
        wait = wait if wait and wait.until > gate.until else gate
    elif wait and wait.reason == "survey_1":
        wait = None
    until = max(now + SURVEY_SILENT_SECONDS, wait.until if wait else 0.0)
    return Intent(target, until, message, SURVEY_REASON, wait)


def pause_reason(intent: Intent) -> str:
    """`autopilot.reason` for the UI."""
    if intent.state is State.REJECTED:
        return intent.reason
    if intent.state is State.SURVEY or (intent.state is State.COOLDOWN and intent.reason in SURVEY_WAITS):
        return SURVEY_REASON
    if intent.state is State.COOLDOWN:
        return "not_accepted_waiting" if intent.reason in POST_WAITS else ""
    return {State.YIELDED: "other_device", State.PAUSED_LOGOUT: "logout"}.get(intent.state, "")


def network_kind(wifi: dict[str, Any], target_ssid: str) -> str:
    """home, foreign, or unknown (wired, or no permission to read the name)."""
    ssid = wifi["ssid"] if wifi["connected"] else ""
    if not ssid:
        return "unknown"
    return "home" if ssid.lower() == target_ssid.lower() or is_gsb_ssid(ssid) else "foreign"


def known_captive(settings: dict[str, Any], facts: Facts) -> bool:
    """A captive answer on a GSB network known by name: `login()` may start without a status read."""
    return facts.internet["captive_portal"] and network_kind(facts.wifi, settings["target_ssid"]) == "home"


def autopilot_action(settings: dict[str, Any], facts: Facts) -> str | None:
    """What the network situation calls for: "login", "probe" (look behind WARP), "wifi" or nothing."""
    portal = facts.portal
    if not settings["auto_pilot"] or facts.internet["online"] or portal.authenticated:
        return None
    if portal.survey:
        return None
    kind = network_kind(facts.wifi, settings["target_ssid"])
    if portal.login_page:  # only ever set for a page received over verified TLS from the portal
        return None if kind == "foreign" else "login"
    warp_on = facts.warp["state"] in ("connected", "connecting")
    if kind == "home" and not portal.reachable and warp_on and settings["pause_warp_for_login"]:
        return "probe"
    if known_captive(settings, facts):  # an overloaded portal may never answer the status check
        return "login"
    if portal.reachable:
        return None
    absent_or_dead = not facts.wifi["connected"] or kind == "foreign"
    if settings["auto_switch_wifi"] and absent_or_dead and not facts.internet["captive_portal"]:
        return "wifi"
    return None
