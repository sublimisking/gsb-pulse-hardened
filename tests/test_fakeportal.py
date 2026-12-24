"""Self-tests of the fake portal, driven by plain requests (no application code)."""

from __future__ import annotations

import re
import ssl

import pytest
import requests

from tests.fakeportal import PASSWORD, TC, FakePortal, FakeProbe, Scenario, format_quota

LOGIN, CHECK, INDEX = "/login.html", "/j_spring_security_check", "/index.html"
LIMIT = "/maksimumCihazHakkiDolu.html"
AJAX = {"Faces-Request": "partial/ajax"}


@pytest.fixture
def portal():
    with FakePortal() as p:
        yield p
    assert p.errors == []


def session(p: FakePortal) -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    s.verify = str(p.certs.root_pem)
    return s


def view_state(html: str) -> str:
    return re.search(r'name="javax\.faces\.ViewState"[^>]*value="([^"]+)"', html).group(1)


def post_login(p, s=None, password=PASSWORD, **extra):
    s = s or session(p)
    page = s.get(p.base_url + LOGIN, timeout=5)
    data = {"j_username": TC, "j_password": password, "javax.faces.ViewState": view_state(page.text), **extra}
    return s, s.post(p.base_url + CHECK, data=data, allow_redirects=False, timeout=5)


def limit_page(p):
    p.login_device("phone")
    s, resp = post_login(p)
    assert resp.status_code == 302 and resp.headers["Location"] == LIMIT
    return s, s.get(p.base_url + LIMIT, timeout=5).text


def kick_data(p, html):
    button = p.scenario.kick_button_id
    return {
        "javax.faces.partial.ajax": "true", "javax.faces.partial.execute": "@all",
        "javax.faces.partial.render": "@all", "javax.faces.source": button, button: button,
        "maxForm": "maxForm", "javax.faces.ViewState": view_state(html),
    }


def kick(p, s, data, headers=AJAX):
    return s.post(p.base_url + LIMIT, data=data, headers=headers, allow_redirects=False, timeout=5)


def logout_data(p, html):
    button = p.scenario.logout_button_id
    return {
        "javax.faces.partial.ajax": "true", "javax.faces.partial.execute": "@all",
        "javax.faces.source": button, button: button, "servisUpdateForm": "servisUpdateForm",
        "javax.faces.ViewState": view_state(html),
    }


def test_login_then_cookieless_status_and_logout(portal):
    _, resp = post_login(portal)
    assert resp.headers["Location"] == INDEX
    assert "JSESSIONID" in resp.cookies  # rotated on authentication
    fresh = session(portal)
    page = fresh.get(portal.base_url + "/", timeout=5)
    assert "mainPanel:kota" in page.text and "20581.72" in page.text
    assert session(portal).get(portal.base_url + LOGIN, timeout=5).url.endswith(INDEX)
    out = fresh.post(portal.base_url + INDEX, data=logout_data(portal, page.text), headers=AJAX, timeout=5)
    assert "<redirect" in out.text
    assert fresh.get(portal.base_url + "/", timeout=5).url.endswith(LOGIN)
    assert (portal.credential_posts, portal.logout_posts, portal.logouts) == (1, 1, 1)
    assert portal.violations == []
    assert PASSWORD not in repr(portal.requests) and TC not in repr(portal.requests)


@pytest.mark.parametrize("mode,location", [("redirect", LOGIN + "?error=true"), ("silent", LOGIN), ("page", None)])
def test_wrong_password_variants(portal, mode, location):
    portal.scenario.wrong_password = mode
    _, resp = post_login(portal, password="nope")
    assert resp.headers.get("Location") == location
    if mode == "page":
        assert "Kullanıcı adı veya şifre hatalı" in resp.text
    assert portal.sessions == {}


@pytest.mark.parametrize("required", [True, False])
def test_login_without_viewstate_or_cookie(portal, required):
    portal.scenario.require_viewstate = portal.scenario.require_cookie = required
    resp = session(portal).post(
        portal.base_url + CHECK, data={"j_username": TC, "j_password": PASSWORD}, allow_redirects=False, timeout=5
    )
    assert resp.headers["Location"] == (LOGIN if required else INDEX)


def test_kick_then_login_on_same_and_new_session(portal):
    s, html = limit_page(portal)
    resp = kick(portal, s, kick_data(portal, html))
    assert f'<redirect url="{INDEX}">' in resp.text
    assert portal.sessions == {} and portal.kicks == 1
    assert post_login(portal, s)[1].headers["Location"] == INDEX
    portal.logout_device("this")
    assert post_login(portal)[1].headers["Location"] == INDEX


@pytest.mark.parametrize("drop", ["maxForm", "maxForm:j_idt45", "javax.faces.source", "javax.faces.partial.execute",
                                  "javax.faces.partial.ajax", "javax.faces.ViewState"])
def test_kick_with_missing_field_is_not_executed(portal, drop):
    s, html = limit_page(portal)
    data = kick_data(portal, html)
    del data[drop]
    resp = kick(portal, s, data)
    assert "<redirect" not in resp.text
    assert portal.sessions == {"phone": TC} and portal.violations and portal.kicks == 0


def test_kick_stale_viewstate_new_session_and_missing_header(portal):
    s, html = limit_page(portal)
    good = kick_data(portal, html)
    assert "<redirect" not in kick(portal, s, good, headers={}).text
    portal.expire_views()
    assert "ViewExpiredException" in kick(portal, s, good).text
    assert f'url="{LOGIN}"' in kick(portal, session(portal), good).text
    assert portal.kicks == 0 and len(portal.violations) == 3


@pytest.mark.parametrize("result,status,marker", [
    ("error", 200, "<error>"), ("http500", 500, "Error"), ("login_redirect", 200, LOGIN), ("login_302", 302, ""),
])
def test_kick_refused(portal, result, status, marker):
    s, html = limit_page(portal)
    portal.scenario.kick_result = result
    resp = kick(portal, s, kick_data(portal, html))
    assert resp.status_code == status and marker in resp.text
    assert portal.sessions == {"phone": TC}


def test_slow_release():
    now = [0.0]
    with FakePortal(Scenario(release_delay=5), clock=lambda: now[0]) as p:
        s, html = limit_page(p)
        kick(p, s, kick_data(p, html))
        assert post_login(p)[1].headers["Location"] == LIMIT
        now[0] = 5.0
        assert post_login(p)[1].headers["Location"] == INDEX


@pytest.mark.parametrize("style,prefix", [("http", "http://127.0.0.1:"), ("https", "https://127.0.0.1:"),
                                          ("offhost", "https://portal.invalid/")])
def test_redirect_styles_and_single_quotes(portal, style, prefix):
    s, html = limit_page(portal)
    portal.scenario.redirect_style, portal.scenario.redirect_quote = style, "'"
    assert f"<redirect url='{prefix}" in kick(portal, s, kick_data(portal, html)).text
    assert post_login(portal)[1].headers["Location"].startswith(prefix)


@pytest.mark.parametrize("result", ["error", "http500", "ignored"])
def test_logout_not_performed(portal, result):
    portal.scenario.logout_result = result
    portal.login_device("this")
    s = session(portal)
    html = s.get(portal.base_url + INDEX, timeout=5).text
    s.post(portal.base_url + INDEX, data=logout_data(portal, html), headers=AJAX, timeout=5)
    assert portal.sessions == {"this": TC} and portal.logouts == 0


def test_logout_with_viewstate_of_another_session_is_stale(portal):
    portal.login_device("this")
    html = session(portal).get(portal.base_url + INDEX, timeout=5).text
    resp = session(portal).post(portal.base_url + INDEX, data=logout_data(portal, html), headers=AJAX, timeout=5)
    assert "ViewExpiredException" in resp.text and portal.logouts == 0


def test_devices_and_one_session_per_account(portal):
    portal.device = "phone"
    post_login(portal)
    portal.device = "this"
    assert session(portal).get(portal.base_url + "/", timeout=5).url.endswith(LOGIN)
    portal.login_device("this")
    assert portal.sessions == {"this": TC}


def test_quota_pages_missing_rows_and_captcha(portal):
    portal.login_device("this")
    s = session(portal)
    portal.scenario.quota_missing_loads = 1
    assert "Paket Tipi" not in s.get(portal.base_url + INDEX, timeout=5).text
    assert "Paket Tipi" in s.get(portal.base_url + INDEX, timeout=5).text
    portal.scenario.lang = "en"
    portal.scenario.packages = [("general", 32768, 0)]
    html = s.get(portal.base_url + INDEX, timeout=5).text
    assert "Total Remaining Quota (MB):</td><td>0.00<" in html
    portal.logout_device("this")
    plain = s.get(portal.base_url + LOGIN, timeout=5).text
    assert "captcha" in plain and "Please enter the captcha" not in plain
    portal.scenario.captcha = "login"
    assert "Please enter the captcha" in s.get(portal.base_url + LOGIN, timeout=5).text


@pytest.mark.parametrize("style,text", [
    ("dot", "16384.50"), ("tr", "16.384,50"), ("en", "16,384.50"), ("comma", "16384,50"),
    ("space_mb", "16 384 MB"), ("gb", "32 GB"), ("gb_nospace", "32GB"), ("thousands_dot", "16.384"),
])
def test_number_formats(style, text):
    value = {"gb": 32768, "gb_nospace": 32768, "space_mb": 16384, "thousands_dot": 16384}.get(style, 16384.5)
    assert format_quota(value, style) == text


@pytest.mark.parametrize("kind", ["502", "503"])
def test_queued_http_errors(portal, kind):
    portal.fail(kind, 2, path=LOGIN)
    s = session(portal)
    codes = [s.get(portal.base_url + LOGIN, timeout=5).status_code for _ in range(3)]
    assert codes == [int(kind), int(kind), 200]


@pytest.mark.parametrize("kind,error", [
    ("timeout", requests.exceptions.ReadTimeout), ("reset", requests.exceptions.ConnectionError),
    ("close", requests.exceptions.ConnectionError), ("tls_drop", requests.exceptions.ConnectionError),
])
def test_queued_network_failures(portal, kind, error):
    portal.fail(kind)
    with pytest.raises(error):
        session(portal).get(portal.base_url + LOGIN, timeout=1)
    assert session(portal).get(portal.base_url + LOGIN, timeout=5).ok


def test_failure_after_processing_changes_state(portal):
    portal.fail("close", method="POST", path=CHECK, after=True)
    with pytest.raises(requests.exceptions.ConnectionError):
        post_login(portal)
    assert portal.sessions == {"this": TC}


@pytest.mark.parametrize("variant", ["wrong_name", "expired", "unknown_root", "missing_intermediate"])
def test_bad_tls_is_refused_and_nothing_reaches_the_portal(variant):
    with FakePortal(tls=variant) as p:
        with pytest.raises(requests.exceptions.SSLError):
            session(p).get(p.base_url + LOGIN, timeout=5)
        assert p.requests == []


def test_missing_intermediate_verifies_with_bundled_chain():
    with FakePortal(tls="missing_intermediate") as p:
        context = ssl.create_default_context(cafile=str(p.certs.root_pem))
        context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
        context.load_verify_locations(cafile=str(p.certs.intermediate_pem))
        with requests.adapters.PoolManager(ssl_context=context) as pool:
            assert pool.request("GET", p.base_url + LOGIN, timeout=5).status == 200


@pytest.mark.parametrize("mode,path,status", [
    ("online", "/generate_204", 204), ("online", "/connecttest.txt", 200),
    ("captive", "/generate_204", 302), ("wrong_body", "/generate_204", 200),
])
def test_probe(mode, path, status):
    with FakeProbe(mode) as probe:
        resp = requests.get(probe.base_url + path, allow_redirects=False, timeout=5)
        assert resp.status_code == status


def test_probe_hang():
    with FakeProbe("hang") as probe:
        with pytest.raises(requests.exceptions.ReadTimeout):
            requests.get(probe.base_url + "/generate_204", timeout=0.5)


@pytest.mark.parametrize("style", ["redirect", "page"])
def test_survey_until_it_was_seen_n_times(portal, style):
    portal.scenario.survey, portal.scenario.survey_style, portal.scenario.survey_left = "login", style, 2
    s = session(portal)
    texts = [s.get(portal.base_url + "/", timeout=5).text for _ in range(3)]
    assert ["anketForm" in t for t in texts] == [True, True, False] and "j_username" in texts[2]
    portal.scenario.announcement = True
    assert "duyuruForm" in s.get(portal.base_url + "/", timeout=5).text
