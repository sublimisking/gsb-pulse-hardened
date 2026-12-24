"""A survey page of the portal, end to end in virtual time."""

import pytest

from pulse.monitor import SURVEY_TITLE
from pulse.portal.client import MSG_SURVEY
from tests.fakeportal import TC

HOUR = 3600


def shown(home):
    return home.state["autopilot"]["reason"]


def told(home):
    return [n["title"] for n in home.of("notify")].count(SURVEY_TITLE)


def verified(home):
    return home.service._vault.credentials().verified


def status_reads(portal):
    return len(portal.requests_to("/"))


@pytest.fixture(autouse=True)
def never_sent(portal):
    yield
    assert portal.survey_posts == 0


def test_before_login_nothing_is_sent_and_it_goes_on_by_itself(home, portal):
    portal.scenario.survey = "login"
    home.run(HOUR)
    assert (portal.credential_posts, told(home), home.intent, shown(home)) == (0, 1, "survey", "survey_required")
    assert home.state["yield_message"] == MSG_SURVEY and home.state["overall_status"] == "portal_login_needed"
    assert 50 <= status_reads(portal) <= 62
    portal.scenario.survey = None
    home.run(100)
    assert (portal.credential_posts, home.state["overall_status"], shown(home)) == (1, "connected", "")

    portal.logout_device("this")
    portal.scenario.survey = "login"
    home.run(200)
    assert told(home) == 2 and portal.credential_posts == 1  # a new occurrence


def test_after_login_one_password_is_enough(home, portal):
    portal.scenario.survey = "session"
    home.run(3 * HOUR)
    assert (portal.credential_posts, told(home), home.intent, home.engine._posts) == (1, 1, "survey", 0)
    portal.scenario.survey_left = 1  # filled in
    home.run(150)
    assert portal.credential_posts == 1 and home.state["overall_status"] == "connected" and shown(home) == ""


def test_seen_only_after_the_password_it_is_sent_ever_more_rarely(home, portal):
    """The status page shows the login form all the time, so its end cannot be seen there."""
    portal.scenario.survey = "post"
    counts = []
    for seconds in (500, 200, 1600, 400, 6900, 500):  # sent at about 0, 600, 2400 and 9600 seconds
        home.run(seconds)
        counts.append(portal.credential_posts)
        assert shown(home) == "survey_required"
    assert counts == [1, 2, 2, 3, 3, 4] and told(home) == 1
    portal.scenario.survey = None
    portal.login_device("this")  # signed in with the browser
    home.run(100)
    assert portal.credential_posts == 4 and home.state["overall_status"] == "connected"


def test_a_survey_neither_counts_against_the_password_nor_proves_it(home, portal):
    """A portal may show it before it looks at the password; a wrong one must still stop after 6 attempts."""
    portal.scenario.survey, portal.scenario.wrong_password = "post", "silent"
    portal.accounts[TC] = "baska"
    home.engine._posts = 5
    home.run(60)
    assert (portal.credential_posts, home.engine._posts, home.intent) == (1, 0, "survey") and not verified(home)
    portal.scenario.survey = None
    home.run(6 * HOUR)
    assert portal.credential_posts == 1 + 6 and home.intent == "rejected"
    assert shown(home) == "not_accepted_stopped" and not verified(home)


def test_a_click_tries_at_once(home, portal):
    portal.scenario.survey = "session"
    home.run(60)
    result = home.service.connect()
    assert (result["ok"], result["status"], result["message"]) == (False, "survey_required", MSG_SURVEY)
    assert portal.credential_posts == 1 and told(home) == 1
    portal.scenario.survey = None
    assert home.service.connect()["ok"] and shown(home) == ""


def test_a_click_that_meets_it_is_not_also_announced(home, portal):
    portal.scenario.survey = "login"
    assert home.service.connect()["status"] == "survey_required"
    home.run(300)
    assert told(home) == 0 and shown(home) == "survey_required"


def test_shown_without_autopilot(home, portal):
    home.service.update_settings({"auto_pilot": False})
    portal.scenario.survey = "login"
    home.run(100)
    assert (shown(home), told(home)) == ("survey_required", 1)
    portal.scenario.survey = None
    home.run(200)
    assert shown(home) == "" and portal.credential_posts == 0


def test_found_and_followed_behind_warp(home, portal):
    portal.scenario.survey = "login"
    home.warp.on = True
    home.net = "captive"
    home.run(HOUR)
    assert portal.credential_posts == 0 and shown(home) == "survey_required" and told(home) == 1 and home.warp.on
    portal.scenario.survey = None
    home.run(700)
    assert portal.credential_posts == 1 and "this" in portal.sessions


def test_instead_of_the_quota_while_online(home, portal):
    portal.login_device("this")
    portal.scenario.survey = "session"
    home.net = "online"
    home.run(HOUR)
    state = home.state
    assert (state["overall_status"], shown(home), told(home)) == ("connected_no_portal", "survey_required", 1)
    assert status_reads(portal) <= 62 and portal.credential_posts == 0
    portal.scenario.survey = None
    home.run(100)
    assert home.state["overall_status"] == "connected" and shown(home) == ""


def test_online_behind_warp_it_is_not_claimed_any_more(home, portal):
    portal.scenario.survey = "login"
    home.run(100)
    home.warp.on, home.net = True, "online"  # filled in and signed in with the browser; the portal is now hidden
    home.run(100)
    assert home.state["overall_status"] == "connected_no_portal" and shown(home) == ""


def test_the_users_logout_stays_the_reason(home, portal):
    home.run(30)
    home.service.disconnect()
    portal.scenario.survey = "login"
    home.run(300)
    assert shown(home) == "logout" and told(home) == 0


def test_no_password_into_an_overloaded_portal_while_it_is_open(home, portal):
    """After a click ran into timeouts, the direct login without a login page stays off."""
    portal.scenario.survey = "login"
    home.run(60)
    portal.fail("503", 400)
    assert home.service.connect()["status"] == "unreachable"
    clicked = portal.credential_posts
    home.run(600)
    assert portal.credential_posts == clicked


def test_a_notice_about_a_survey_changes_nothing(home, portal):
    portal.scenario.announcement = True
    home.run(100)
    assert home.state["overall_status"] == "connected" and told(home) == 0
