"""PortalClient against the independent fake portal."""

import logging

import pytest

from portal_helpers import FakeTime, creds, make_client
from pulse.portal import client as client_module
from pulse.portal import parsing
from tests.fakeportal import OWNER, PASSWORD, TC, FakePortal, Scenario, pages

LOGIN, CHECK, INDEX = "/login.html", "/j_spring_security_check", "/index.html"
LIMIT = "/maksimumCihazHakkiDolu.html"


@pytest.fixture
def time():
    return FakeTime()


@pytest.fixture
def portal(time):
    with FakePortal(clock=time.clock) as p:
        yield p
    assert p.errors == []


@pytest.fixture
def client(portal, time):
    return make_client(portal, time)


def limited(portal, client, **kwargs):
    """Log in while the phone holds the session; returns the device-limit result."""
    portal.login_device("phone")
    result = client.login(creds(), **kwargs)
    assert result.status == "needs_kick_confirmation"
    return result


# -- login


def test_normal_login(portal, client):
    steps = []
    result = client.login(creds(), on_progress=steps.append)
    assert (result.status, result.owner_name, result.posted, result.kicked) == ("connected", OWNER, True, False)
    assert steps == ["Giriş yapılıyor (1/6. deneme)…"] * 2
    post = portal.requests_to(CHECK)[0]
    assert post.form["submit"] == "Giriş" and post.form["javax.faces.ViewState"]
    assert post.headers["referer"] == portal.base_url + LOGIN and post.headers["origin"] == portal.base_url
    assert portal.violations == [] and portal.credential_posts == 1


def test_already_logged_in(portal, client):
    portal.login_device("this")
    result = client.login(creds())
    assert (result.status, result.owner_name, result.posted) == ("already_connected", OWNER, False)
    assert portal.credential_posts == 0


def test_password_is_sent_as_typed_and_tc_is_stripped(portal, client):
    portal.accounts[TC] = " Bosluklu "
    assert client.login(creds(" Bosluklu ", f" {TC} ")).status == "connected"


@pytest.mark.parametrize("bad", [creds(""), creds(tc="  ")])
def test_missing_credentials(portal, client, bad):
    result = client.login(bad)
    assert (result.status, result.posted, portal.requests) == ("invalid_credentials", False, [])


@pytest.mark.parametrize("variant,posts,message", [
    ("redirect", 1, client_module.MSG_WRONG_PASSWORD),
    ("page", 1, client_module.MSG_WRONG_PASSWORD),
    ("silent", 2, client_module.MSG_NOT_ACCEPTED),
])
@pytest.mark.parametrize("retries", [1, 6])
def test_wrong_password_post_counts(portal, client, variant, posts, message, retries):
    portal.scenario.wrong_password = variant
    result = client.login(creds("yanlis"), retries=retries)
    assert (result.status, result.message) == ("invalid_credentials", message)
    assert portal.credential_posts == posts
    assert result.silent_rejections == (2 if variant == "silent" else 0)


def test_silent_rejections_are_counted_for_every_status(portal, client, monkeypatch):
    portal.scenario.wrong_password = "silent"
    submit = client._submit

    def then_overloaded(*args):
        result = submit(*args)
        portal.fail("503", 100)
        return result

    monkeypatch.setattr(client, "_submit", then_overloaded)
    result = client.login(creds("yanlis"), peak_mode=False)
    assert (result.status, result.silent_rejections, portal.credential_posts) == ("unreachable", 1, 1)


def test_silent_once_then_connected(portal, client, monkeypatch):
    portal.scenario.wrong_password = "silent"
    portal.accounts[TC] = "baska"
    submit = client._submit

    def then_fixed(*args):
        result = submit(*args)
        portal.accounts[TC] = PASSWORD
        return result

    monkeypatch.setattr(client, "_submit", then_fixed)
    result = client.login(creds())
    assert (result.status, result.silent_rejections, portal.credential_posts) == ("connected", 1, 2)


@pytest.mark.parametrize("where", ["login", "result"])
def test_captcha_in_body_stops(portal, client, where):
    portal.scenario.captcha = where
    result = client.login(creds())
    assert result.status == "captcha_required"
    assert portal.credential_posts == (0 if where == "login" else 1)


@pytest.mark.parametrize("phrase", [
    "Güvenlik kodu uygulaması yakında", "Kullanıcı adı veya şifre hatalı diyorsa bize yazın",
    "MAKSİMUM CİHAZ HAKKI DOLU uyarısı hakkında",
])
def test_marker_phrase_in_an_announcement_does_not_hide_success(portal, client, phrase):
    portal.scenario.packages = [(phrase, 5120.0, 100.0)]
    assert client.login(creds()).status == "connected"
    assert client.login(creds()).status == "already_connected"


def test_missing_viewstate_is_accepted_if_the_portal_does(portal, client, monkeypatch):
    portal.scenario.require_viewstate = False
    monkeypatch.setattr(parsing, "extract_view_state", lambda html: "")
    assert client.login(creds()).status == "connected"
    assert "javax.faces.ViewState" not in portal.requests_to(CHECK)[0].form


def test_missing_viewstate_refused_is_two_posts_at_most(portal, client, monkeypatch):
    monkeypatch.setattr(parsing, "extract_view_state", lambda html: "")
    assert client.login(creds()).status == "invalid_credentials"
    assert portal.credential_posts == 2


# -- redirects


@pytest.mark.parametrize("style", ["relative", "https", "http"])
def test_redirects_to_the_portal_stay_on_https(portal, client, style):
    portal.scenario.redirect_style = style
    assert client.login(creds()).status == "connected"
    assert client.status().authenticated


def test_foreign_redirect_after_the_post_is_not_followed(portal, client):
    portal.scenario.redirect_style = "offhost"
    result = client.login(creds())
    assert result.status == "error" and "harici bir adrese" in result.message
    assert portal.credential_posts == 1


def test_foreign_redirect_before_the_post_keeps_the_password(portal, client):
    portal.login_device("this")  # GET /login.html now redirects
    portal.scenario.redirect_style = "offhost"
    result = client.login(creds())
    assert (result.status, result.posted, portal.credential_posts) == ("error", False, 0)
    portal.logout_device("this")  # GET / now redirects
    status = client.status()
    assert not status.reachable and status.error == "Giriş sayfası farklı bir adrese yönlendirdi."


@pytest.mark.parametrize("target", [
    "https://evil.example/", "//evil.example/", "https://127.0.0.1:1/", "ftp://127.0.0.1/", "http://127.0.0.1:81/",
    "https://127.0.0.1.evil.example/", "https://[bad/", "javascript:alert(1)",
])
def test_foreign_targets_are_refused(client, target):
    with pytest.raises(client_module._ForeignHost):
        client._resolve(target)


@pytest.mark.parametrize("target", ["https://evil.example\\@127.0.0.1/a", "http://user:pw@127.0.0.1/a"])
def test_resolved_urls_are_rebuilt_on_the_portal_origin(portal, target):
    c = client_module.PortalClient("https://127.0.0.1")
    assert c._resolve(target) == "https://127.0.0.1/a"


# -- overload


@pytest.mark.parametrize("kind", ["503", "502", "timeout", "reset", "close"])
def test_overloaded_login_page_is_retried(portal, client, time, kind):
    portal.fail(kind, 1, path=LOGIN)
    assert client.login(creds()).status == "connected"
    assert portal.credential_posts == 1 and len(time.sleeps) == 1


def test_gives_up_after_the_budget_with_growing_timeouts(portal, client, time):
    portal.fail("503", 100)
    result = client.login(creds(), peak_mode=False)
    assert (result.status, result.posted) == ("unreachable", False)
    assert result.message == "6 denemede giriş sayfasından onay alınamadı."
    assert client.timeouts == [(2.5, 4), (2.5, 4), (3.0, 5), (3.5, 6), (4.0, 7), (4.5, 8)]
    assert len(time.sleeps) == 5 and all(0.35 < s < 2.7 for s in time.sleeps)


@pytest.mark.parametrize("kind", ["timeout", "reset", "503"])
def test_unanswered_post_checks_the_session_before_posting_again(portal, client, kind):
    portal.fail(kind, 1, path=CHECK, after=True)  # processed, answer lost
    result = client.login(creds())
    assert (result.status, result.owner_name, portal.credential_posts) == ("connected", OWNER, 1)


def test_unprocessed_post_is_sent_again_after_the_check(portal, client):
    portal.fail("close", 1, path=CHECK)
    assert client.login(creds(), peak_mode=False).status == "connected"
    paths = [r.path for r in portal.requests]
    assert paths[:4] == [LOGIN, CHECK, INDEX, LOGIN] and portal.credential_posts == 2


def test_no_second_post_while_the_check_itself_fails(portal, client):
    portal.fail("close", 1, path=CHECK)
    portal.fail("503", 100, path=INDEX)
    result = client.login(creds())
    assert (result.status, result.posted, portal.credential_posts) == ("unreachable", True, 1)


def test_peak_mode_races_two_login_pages(portal, client):
    portal.fail("503", 2, path=LOGIN)  # first attempt, then one of the two racers
    assert client.login(creds()).status == "connected"
    assert len(portal.requests_to(LOGIN, "GET")) == 3 and portal.credential_posts == 1


def test_peak_mode_posts_directly_after_two_timeouts(portal, client):
    portal.scenario.require_viewstate = portal.scenario.require_cookie = False
    portal.fail("timeout", 100, path=LOGIN)
    steps = []
    assert client.login(creds(), on_progress=steps.append).status == "connected"
    post = portal.requests_to(CHECK)[0]
    assert "javax.faces.ViewState" not in post.form and post.session_id == ""
    assert "Giriş yapılıyor (3/6. deneme)…" in steps


def test_refused_direct_post_is_followed_by_a_proper_one(portal, client):
    portal.fail("timeout", 3, path=LOGIN)  # attempt 1 and both racers of attempt 2
    result = client.login(creds())
    assert (result.status, portal.credential_posts) == ("connected", 2)


def test_no_race_and_no_direct_post_without_peak_mode(portal, client):
    portal.fail("timeout", 3, path=LOGIN)
    assert client.login(creds(), peak_mode=False).status == "connected"
    assert len(portal.requests_to(LOGIN, "GET")) == 4 and portal.credential_posts == 1


# -- device limit and kick


def test_limit_ask_returns_a_ticket_without_secrets(portal, client):
    result = limited(portal, client)
    assert portal.kick_posts == 0 and portal.sessions == {"phone": TC}
    assert "10.22.4.18" in result.kick.device_summary
    everything = repr(result) + repr(vars(result.kick)) + repr(vars(result.kick.form))
    assert PASSWORD not in everything and TC not in everything
    assert "JSESSIONID" not in repr(result) and "10.22.4.18" in repr(result)

    done = client.kick_and_login(creds(), result.kick)
    assert (done.status, done.message, done.kicked) == ("connected", client_module.MSG_KICKED, True)
    assert (portal.kicks, portal.sessions, portal.violations) == (1, {"this": TC}, [])


def test_limit_never_leaves_the_other_device_alone(portal, client):
    limited(portal, client)  # policy "never": the engine drops the ticket
    assert portal.kick_posts == 0 and portal.sessions == {"phone": TC}


@pytest.mark.parametrize("style,quote", [("relative", '"'), ("http", "'"), ("https", "'")])
def test_kick_redirect_styles(portal, client, style, quote):
    ticket = limited(portal, client).kick
    portal.scenario.redirect_style, portal.scenario.redirect_quote = style, quote
    result = client.kick_and_login(creds(), ticket)
    assert (result.status, portal.kicks) == ("connected", 1)


def test_limit_on_the_last_attempt_still_logs_in_after_the_kick(portal, client):
    portal.fail("503", 2, path=LOGIN)
    ticket = limited(portal, client, retries=3, peak_mode=False).kick
    result = client.kick_and_login(creds(), ticket)
    assert (result.status, portal.kicks, portal.sessions) == ("connected", 1, {"this": TC})


def test_slow_release_is_polled_with_a_single_kick(portal, client, time):
    portal.scenario.release_delay = 8.0
    result = client.kick_and_login(creds(), limited(portal, client).kick)
    assert (result.status, portal.kick_posts) == ("connected", 1)


def test_release_slower_than_the_window_means_two_kicks_at_most(portal, client, time):
    portal.scenario.release_delay = 1000.0
    start = time.now
    result = client.kick_and_login(creds(), limited(portal, client).kick)
    assert (result.status, result.kicked) == ("other_device_connected", True)
    assert portal.kick_posts == 2 and 20 <= time.now - start < 30


@pytest.mark.parametrize("refusal", ["error", "http500", "login_redirect", "login_302"])
def test_refused_kick_is_not_success(portal, client, refusal):
    portal.scenario.kick_result = refusal
    result = client.kick_and_login(creds(), limited(portal, client).kick)
    assert (result.status, result.kicked) == ("error", False)
    assert portal.kick_posts == 2 and portal.sessions == {"phone": TC}


def test_expired_view_starts_over_with_a_fresh_ticket(portal, client):
    ticket = limited(portal, client).kick
    portal.expire_views()
    result = client.kick_and_login(creds(), ticket)
    assert (result.status, portal.kick_posts, portal.kicks) == ("connected", 2, 1)


@pytest.mark.parametrize("old", [True, False])
def test_ticket_older_than_90_s_is_not_used(portal, client, time, old):
    ticket = limited(portal, client).kick
    time.now += 91 if old else 89
    assert client.kick_and_login(creds(), ticket).status == "connected"
    assert (portal.kick_posts, portal.credential_posts) == (1, 3 if old else 2)


def test_other_device_already_gone_needs_no_kick(portal, client, time):
    ticket = limited(portal, client).kick
    portal.logout_device("phone")
    time.now += 91
    result = client.kick_and_login(creds(), ticket)
    assert (result.status, result.kicked, portal.kick_posts) == ("connected", False, 0)


def test_lost_kick_answer_starts_over(portal, client):
    ticket = limited(portal, client).kick
    portal.fail("close", 1, method="POST", path=LIMIT, after=True)
    assert client.kick_and_login(creds(), ticket).status == "connected"
    assert portal.kick_posts == 1


def test_overload_after_the_kick_is_retried(portal, client):
    ticket = limited(portal, client).kick
    portal.fail("503", 2, path=LOGIN)
    result = client.kick_and_login(creds(), ticket)
    assert (result.status, portal.kick_posts) == ("connected", 1)


def test_limit_page_without_a_form(portal, client, monkeypatch):
    monkeypatch.setattr(parsing, "parse_kick_form", lambda html: None)
    portal.login_device("phone")
    result = client.login(creds())
    assert (result.status, result.kick) == ("other_device_connected", None)


# -- cancel


@pytest.mark.parametrize("answers,posts", [([True], 0), ([False, True], 0)])
def test_cancel_before_the_password_is_sent(portal, client, answers, posts):
    result = client.login(creds(), cancelled=lambda: answers.pop(0))
    assert (result.status, result.posted, portal.credential_posts) == ("cancelled", False, posts)


def test_cancel_during_retries_and_kick(portal, client, time):
    portal.fail("503", 1, path=LOGIN)
    assert client.login(creds(), cancelled=lambda: bool(portal.requests)).status == "cancelled"
    assert time.sleeps == []
    ticket = limited(portal, client).kick
    assert client.kick_and_login(creds(), ticket, cancelled=lambda: True).status == "cancelled"
    assert portal.kick_posts == 0


# -- logout


@pytest.mark.parametrize("lang", ["tr", "en"])
def test_logout_is_confirmed_by_the_login_page(portal, client, lang):
    portal.scenario.lang = lang
    portal.login_device("this")
    result = client.logout()
    assert (result.confirmed, result.message) == (True, "Oturum kapatıldı.")
    assert portal.sessions == {} and portal.violations == []


def test_logout_without_a_session(portal, client):
    result = client.logout()
    assert result.confirmed and portal.logout_posts == 0


@pytest.mark.parametrize("outcome", ["ignored", "error", "http500"])
def test_unconfirmed_logout_is_reported(portal, client, outcome):
    portal.scenario.logout_result = outcome
    portal.login_device("this")
    assert not client.logout().confirmed
    assert portal.logout_posts == 1 and portal.sessions == {"this": TC}


def test_logout_with_a_lost_answer_is_still_checked(portal, client):
    portal.login_device("this")
    portal.fail("close", 1, method="POST", path=INDEX, after=True)
    assert client.logout().confirmed


def test_logout_when_unreachable(portal, client):
    portal.fail("503", 10)
    assert not client.logout().confirmed


# -- status and quota


@pytest.mark.parametrize("lang", ["tr", "en"])
@pytest.mark.parametrize("style", ["dot", "tr", "en", "comma", "space_mb", "gb", "gb_nospace", "thousands_dot"])
def test_quota_in_every_number_format(portal, client, lang, style):
    portal.scenario = Scenario(lang=lang, number_format=style,
                               packages=[("social", 5120.0, 2048.0), ("general", 32768.0, 16384.0)])
    portal.login_device("this")
    data = client.status().to_dict()
    assert data["authenticated"] and data["session_seconds"] == 4325 and data["owner_name"] == OWNER
    assert (data["primary"]["total_mb"], data["primary"]["remaining_mb"]) == (32768.0, 16384.0)
    assert (data["social"]["total_mb"], data["social"]["remaining_mb"]) == (5120.0, 2048.0)


@pytest.mark.parametrize("style", ["dot", "tr", "gb", "thousands_dot"])
def test_zero_remaining(portal, client, style):
    portal.scenario.packages, portal.scenario.number_format = [("general", 32768.0, 0.0)], style
    portal.login_device("this")
    primary = client.status().primary_package()
    assert (primary.remaining_mb, primary.percent_used, primary.daily_budget_mb) == (0, 100, 0)


@pytest.mark.parametrize("missing,packages", [(1, 2), (5, 0)])
def test_quota_rows_missing_at_first_load_are_read_once_more(portal, client, time, missing, packages):
    portal.scenario.quota_missing_loads = missing
    portal.login_device("this")
    status = client.status()
    assert status.authenticated and len(status.packages) == packages
    assert time.sleeps == [0.65] and len(portal.requests) == 2


def test_status_without_a_session(portal, client, time):
    status = client.status()
    assert (status.reachable, status.authenticated, status.login_page) == (True, False, True)
    assert status.fetched_at == time.now


@pytest.mark.parametrize("kind,reachable,error", [
    ("503", True, "HTTP 503"), ("timeout", False, "Giriş sayfası zamanında yanıt vermedi."),
    ("reset", False, "Giriş sayfasına ulaşılamıyor."),
])
def test_status_errors(portal, client, kind, reachable, error):
    portal.fail(kind)
    status = client.status()
    assert (status.reachable, status.authenticated, status.login_page) == (reachable, False, False)
    assert status.error == error


# -- privacy


def test_nothing_secret_is_logged_or_kept_in_last_error(portal, client, caplog, capfd):
    caplog.set_level(logging.DEBUG)
    portal.fail("503", 1, path=CHECK)
    steps = []
    client.login(creds(), on_progress=steps.append)
    assert client.last_error == "POST /j_spring_security_check: HTTP 503"
    out, err = capfd.readouterr()
    text = " ".join([caplog.text, out, err, client.last_error, *steps])
    session_ids = [r.session_id for r in portal.requests if r.session_id]
    assert session_ids
    for secret in [TC, PASSWORD, OWNER, "ViewState", *session_ids]:
        assert secret not in text


def test_sessions_are_closed(portal, time, monkeypatch):
    client = make_client(portal, time)
    opened, closed = [], []
    original = client._session

    def tracked(*args):
        session = original(*args)
        opened.append(session)
        close = session.close
        monkeypatch.setattr(session, "close", lambda: (closed.append(session), close()))
        return session

    client._session = tracked
    portal.fail("503", 1, path=LOGIN)
    client.login(creds())
    client.status()
    client.logout()
    for _ in range(100):  # the losing racer closes on its own thread
        if all(s in closed for s in opened):
            break
        __import__("time").sleep(0.02)
    assert len(opened) >= 5 and all(s in closed for s in opened)


# -- survey


@pytest.mark.parametrize("style", ["redirect", "page"])
@pytest.mark.parametrize("where,posts", [("login", 0), ("session", 1), ("post", 1)])
def test_survey_at_login(portal, client, where, posts, style):
    portal.scenario.survey, portal.scenario.survey_style = where, style
    result = client.login(creds())
    assert (result.status, result.posts, result.survey_after_post) == ("survey_required", posts, posts == 1)
    assert not result.accepted and result.silent_rejections == 0
    assert portal.credential_posts == posts and portal.survey_posts == 0


@pytest.mark.parametrize("where", ["login", "session"])
def test_survey_on_the_status_page_until_it_is_done(portal, client, where):
    if where == "session":
        portal.login_device("this")
    portal.scenario.survey, portal.scenario.survey_left = where, 2
    for _ in range(2):
        status = client.status()
        assert (status.survey, status.reachable, status.authenticated) == (True, True, False)
    status = client.status()
    assert (status.survey, status.authenticated, status.login_page) == (False, where == "session", where == "login")


def test_survey_after_a_kick_sends_no_password(portal, client):
    ticket = limited(portal, client).kick
    portal.scenario.survey, portal.scenario.kick_redirect = "login", "/anket.html"
    result = client.kick_and_login(creds(), ticket)
    assert (result.status, result.kicked, result.posts, portal.kicks) == ("survey_required", True, 0, 1)
    assert portal.credential_posts == 1 and portal.survey_posts == 0


def test_survey_after_a_lost_answer(portal, client):
    portal.scenario.survey = "session"
    portal.fail("close", method="POST", path=CHECK, after=True)
    result = client.login(creds())
    assert (result.status, result.posts, result.survey_after_post) == ("survey_required", 1, True)


@pytest.mark.parametrize("answer,after_post,rejections", [("blank", True, 0), ("form", False, 1)])
def test_survey_on_the_verify_page(portal, client, monkeypatch, answer, after_post, rejections):
    """A login form as the answer to the POST is a silent refusal, whatever the next page says."""
    portal.scenario.survey = "session"
    submit, get_ok = client._submit, client._get_ok
    text = "<html><body></body></html>" if answer == "blank" else pages.login_page("tr", "VS:1")
    pending = []

    def one_page(*args):
        return pending.pop() if pending else get_ok(*args)

    def one_submit(*args):
        pending.append(client_module._Page(200, portal.base_url + "/x.html", text))
        return submit(*args)

    monkeypatch.setattr(client, "_get_ok", one_page)
    monkeypatch.setattr(client, "_submit", one_submit)
    result = client.login(creds())
    assert (result.status, result.survey_after_post, result.silent_rejections) == ("survey_required", after_post, rejections)


def test_a_notice_about_a_survey_does_not_stop_the_login(portal, client):
    portal.scenario.announcement = True
    status = client.status()
    assert (status.survey, status.login_page, status.authenticated) == (False, False, False)
    assert client.login(creds()).status == "connected"
    portal.scenario.packages = [("Zorunlu anket: anketi doldurun", 5120.0, 100.0)]
    assert client.status().authenticated


def test_wrong_password_text_wins_over_a_survey_notice(portal, client, monkeypatch):
    survey_page = pages.survey_page
    monkeypatch.setattr(pages, "survey_page", lambda *a: survey_page(*a).replace(
        "<h2>", "<p>Kullanıcı adı veya şifre hatalı.</p><h2>"))
    portal.scenario.survey, portal.scenario.survey_style = "post", "page"
    result = client.login(creds("yanlis"))
    assert (result.status, result.message) == ("invalid_credentials", client_module.MSG_WRONG_PASSWORD)


@pytest.mark.parametrize("style", ["redirect", "page"])
def test_logout_behind_a_survey_says_what_to_do(portal, client, style):
    portal.login_device("this")
    portal.scenario.survey, portal.scenario.survey_style = "session", style
    result = client.logout()
    assert not result.confirmed and "anket" in result.message and "tarayıcıda" in result.message
    assert portal.logout_posts == 0 and portal.survey_posts == 0
    portal.scenario.survey = None
    assert client.logout().confirmed
