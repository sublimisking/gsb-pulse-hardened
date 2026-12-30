"""One real, hidden WebView2 window with a fake service: lock, CSP, bridge and UI logic together.

pywebview runs one GUI loop per process, so one run collects the results and the tests read them.
The UI under test is the shipped page; nothing here touches the network or the real profile.
"""

from __future__ import annotations

import ctypes
import json
import time
import traceback

import pytest
import webview
from host_fakes import ACCOUNTS, DNS, PACKAGE, SNAPSHOT, FakeService
from window_driver import run_window

from host.instance import SingleInstance

CHECKS = []
LAYOUT_FAULTS = """(() => {
  const faults = [];
  for (const e of document.querySelectorAll('body *')) {
    if (!e.checkVisibility() || e.closest('svg, .sr-only')) continue;
    const box = e.getBoundingClientRect(), style = getComputedStyle(e), name = e.id || e.className || e.tagName;
    if (box.right > innerWidth + 1) faults.push('outside ' + name);
    if (style.overflowX !== 'visible' && e.scrollWidth > e.clientWidth + 1) faults.push('cut off ' + name);
    if (e.matches('button, select, summary, input:not([type=checkbox], [type=radio])') && box.height < 35.5) faults.push('low ' + name);
    const text = [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (text && parseFloat(style.fontSize) < 13) faults.push('small text ' + name);
  }
  return faults;
})()"""


def check(function):
    CHECKS.append(function)
    return function


@check
def page_and_bridge_work_under_the_csp(page):
    page.wait("document.querySelector('#hero-title').textContent", "İnternete bağlısınız")
    page.wait("document.querySelectorAll('.log-row').length", 300)
    assert ("get_state",) in page.service.calls
    assert page.value("getComputedStyle(document.body).userSelect") == "none"
    assert page.value("getComputedStyle(document.querySelector('#accounts-grid .meter-fill')).width !== 'auto'")


@check
def csp_blocks_eval_inline_script_and_network(page):
    page.js("""window.__bad = []; document.addEventListener('securitypolicyviolation',
               (e) => window.__bad.push(e.effectiveDirective));
               setTimeout(() => new Function('window.__evil = 1')());
               const s = document.createElement('script'); s.textContent = 'window.__evil = 2';
               document.head.appendChild(s);
               fetch('http://127.0.0.1:9/').catch(() => {});
               new Image().src = 'http://127.0.0.1:9/x.png';""")
    page.wait("['script-src', 'script-src-elem', 'connect-src', 'img-src'].every((d) => window.__bad.includes(d))")
    assert page.value("window.__evil") is None


@check
def no_http_server_and_locked_settings(page):
    assert webview.http.global_server is None
    assert page.value("location.protocol") == "file:"
    settings = page.core(lambda core: [
        core.Settings.AreDevToolsEnabled, core.Settings.AreDefaultContextMenusEnabled,
        core.Settings.AreBrowserAcceleratorKeysEnabled,
    ])
    assert list(settings) == [False, False, False]
    assert page.on_gui(lambda: page.form.browser.webview.AllowExternalDrop) is False


@check
def navigation_and_new_windows_are_blocked(page):
    before = page.value("location.href")
    page.js("window.__same = 1; window.pywebview.__same = 1;")
    page.core(lambda core: core.Navigate("http://127.0.0.1:9/"))
    page.js("location.href = 'about:blank';")
    page.js("const a = document.createElement('a'); a.href = 'styles.css'; document.body.append(a); a.click(); a.remove();")
    assert page.value("window.open('http://127.0.0.1:9/') === null")
    time.sleep(0.5)
    assert page.value("[location.href, window.__same, window.pywebview.__same]") == [before, 1, 1]


@check
def script_cannot_walk_to_the_vault(page):
    """Raw bridge messages, as hostile page script would send them."""
    page.js("""const pw = window.pywebview; window.__leaks = [];
               for (const name of ['service.vault.get_account_credentials', '_service.vault.get_account_credentials',
                                   'connect.__globals__.get', 'connect.__closure__.__getitem__',
                                   'connect.__self__.vault.get_account_credentials']) {
                 pw._returnValuesCallbacks[name] = { x: (r) => window.__leaks.push(r.value) };
                 pw._jsApiCallback(name, [], 'x');
               }""")
    time.sleep(0.3)
    assert page.value("window.__leaks") == []


@check
def bridge_errors_are_shown_and_switches_go_back(page):
    page.service.answers["update_settings"] = RuntimeError("gizli ayrıntı")
    page.click("#quick-autopilot-toggle")
    page.wait("document.querySelector('.toast-item.error span')?.textContent"
              " === 'İşlem tamamlanamadı. Yeniden deneyin. Ne olduğu kayıt dosyasında yazıyor.'")
    page.wait("document.querySelector('#quick-autopilot-toggle').checked")
    page.service.answers.clear()
    page.js("document.querySelectorAll('.toast-item').forEach((t) => t.remove());")


@check
def errors_are_visible_inside_the_account_dialog(page):
    page.service.answers["add_account"] = {"ok": False, "message": "Kasa yazılamadı."}
    page.click("#btn-add-account")
    page.js("""document.querySelector('#acc-label').value = 'Deneme';
               document.querySelector('#acc-tc').value = '12345678901';
               document.querySelector('#acc-pw').value = ' bosluk ';""")
    page.click("#btn-acc-save")
    page.wait("document.querySelector('#account-dialog[open] .toast-item.error span')?.textContent", "Kasa yazılamadı.")
    assert page.value("document.querySelector('#account-dialog .toast-item').checkVisibility()")
    assert page.service.calls[-1] == ("add_account", "Deneme", "12345678901", " bosluk ", True)
    page.service.answers.clear()
    page.click("#btn-acc-cancel")
    page.wait("document.querySelector('#toast-region').parentElement === document.body")


CARD = """['hero', 'simple'].map((p) => [`#${p}-title`, `#${p}-btn-label`]
             .map((id) => document.querySelector(id).textContent).join(' | '))"""
OFFLINE_PORTAL = {**SNAPSHOT["portal"], "authenticated": False, "primary": None, "fetched_at": 1}


@check
def every_state_says_what_to_do(page):
    """Every status and every autopilot.reason has its own text and one matching button, the same in both modes."""
    limited = {"overall_status": "authenticated_limited"}
    empty = {**SNAPSHOT["portal"], "primary": {**PACKAGE, "remaining_mb": 0.0}}
    login = {"overall_status": "portal_login_needed", "portal": OFFLINE_PORTAL}
    offline = {"overall_status": "offline", "portal": OFFLINE_PORTAL, "wifi": {"connected": False, "ssid": ""}}

    def paused(reason):
        return {**login, "autopilot": {"alive": True, "intent": "any", "reason": reason}}

    cases = [
        ({"overall_status": "connecting", "busy": True, "busy_message": "x"}, "Lütfen bekleyin…", "Bekleyin…"),
        ({}, "İnternete bağlısınız", "Bağlantıyı kontrol et"),
        ({"overall_status": "connected_no_portal"}, "İnternete bağlısınız", "Kotayı yenile"),
        (limited, "Oturumunuz açık ama internet yanıt vermiyor", "Yeniden bağlan"),
        ({**limited, "portal": empty}, "Genel kotanız bitmiş", "Kotayı yenile"),
        (login, "Giriş yapmanız gerekiyor", "Bağlan"),
        ({**login, "accounts": []}, "Önce GSB hesabınızı ekleyin", "Hesap ekle"),
        ({**login, "overall_status": "online_non_gsb"}, "İnternetiniz var, ama yurt Wi-Fi'sinden değil", "Yurt girişini yine de dene"),
        (offline, "İnternet bağlantısı yok", "Bağlan"),
        ({**offline, "wifi": SNAPSHOT["wifi"]}, "Giriş sayfası yanıt vermiyor", "Yeniden dene"),
        ({**offline, "dns_blocks_quota": True}, "Özel DNS girişi engelliyor olabilir", "Özel DNS'i kapat"),
        ({**offline, "portal": {**OFFLINE_PORTAL, "fetched_at": 0}, "warp": {"label": "—"}}, "Bağlantı kontrol ediliyor…", "Bekleyin…"),
        (paused("other_device"), "Başka bir cihaz bağlı olabilir", "Bu bilgisayara geç"),
        (paused("logout"), "Oturum kapalı", "Bağlan"),
        (paused("password_rejected"), "Kimlik numarası veya şifre yanlış", "Bilgileri düzelt"),
        (paused("not_accepted_waiting"), "Giriş sayfası yoğun görünüyor", "Şimdi dene"),
        (paused("not_accepted_stopped"), "Giriş birkaç denemede onaylanmadı", "Şifreyi kontrol et"),
        (paused("credentials_unreadable"), "Kayıtlı bilgiler okunamıyor", "Bilgileri yeniden yaz"),
        (paused("survey_required"), "Yurt sizden bir anket istiyor", "Anketi tarayıcıda aç"),
        ({**paused("survey_required"), "overall_status": "connected_no_portal"},
         "Yurt sizden bir anket istiyor", "Anketi tarayıcıda aç"),
        (paused("something_new"), "Giriş yapmanız gerekiyor", "Bağlan"),
    ]
    for changes, title, button in cases:
        page.service.push(**{**SNAPSHOT, **changes})
        page.wait(CARD, [f"{title} | {button}"] * 2)
        busy = button == "Bekleyin…"
        assert page.value("document.querySelector('#btn-hero-connect').disabled") == busy, title
        logout = page.value("!document.querySelector('#btn-hero-disconnect').classList.contains('hidden')")
        assert logout == (changes.get("overall_status", "connected") in ("connected", "authenticated_limited")), title
    page.service.push(**SNAPSHOT)


@check
def the_button_does_what_it_says(page):
    """Only a session on another device offers the takeover."""
    login = {**SNAPSHOT, "overall_status": "portal_login_needed", "portal": OFFLINE_PORTAL}

    def press(reason, button="#btn-hero-connect"):
        page.clear_toasts()
        page.service.push(**{**login, "autopilot": {"alive": True, "intent": "any", "reason": reason}})
        page.wait("document.querySelector('#hero-title').textContent === window.pulseStatus.describe(%s).title" % json.dumps(
            page.service.snapshot()))
        page.click(button)

    page.service.answers["takeover"] = {"ok": False, "status": "error", "message": "Geçiş yapılamadı."}
    press("other_device")
    page.wait_toast("Geçiş yapılamadı.")
    assert page.service.calls[-1] == ("takeover",)
    press("logout")
    page.wait_toast("İnternete bağlandınız.")
    assert page.service.calls[-1] == ("connect", None)
    press("not_accepted_stopped", "#btn-hero-alt")
    page.wait_toast("İnternete bağlandınız.")
    calls = len(page.service.calls)
    opened = []
    page.host._open_url = opened.append
    for prefix in ("hero", "simple"):
        press("survey_required", f"#btn-{prefix}-connect")
    deadline = time.monotonic() + 10
    while len(opened) < 2 and time.monotonic() < deadline:
        time.sleep(0.03)
    assert opened == ["https://wifi.gsb.gov.tr"] * 2 and len(page.service.calls) == calls
    press("survey_required", "#btn-simple-alt")
    page.wait_toast("İnternete bağlandınız.")
    assert page.service.calls[-1] == ("connect", None)
    calls = len(page.service.calls)
    for reason in ("password_rejected", "not_accepted_stopped", "credentials_unreadable"):
        press(reason)
        page.wait("[document.querySelector('#account-dialog').open, document.querySelector('#acc-edit-id').value]", [True, "a1"])
        page.click("#btn-acc-cancel")
    assert len(page.service.calls) == calls
    page.service.answers.clear()
    page.clear_toasts()


@check
def a_failed_connect_stays_explained(page):
    """The reason stays on the card after the toast is gone, and goes away once the PC is online."""
    page.service.push(**{**SNAPSHOT, "overall_status": "portal_login_needed", "portal": OFFLINE_PORTAL})
    page.wait("document.querySelector('#hero-btn-label').textContent", "Bağlan")
    for status, title, button in [
        ("unreachable", "Giriş sayfası yanıt vermiyor", "Yeniden dene"),
        ("ssl_error", "Giriş sayfasının gerçek olduğu doğrulanamadı", "Yeniden dene"),
        ("wifi_failed", "Yurt Wi-Fi'sine bağlanılamadı", "Yeniden dene"),
        ("error", "Giriş tamamlanamadı", "Yeniden dene"),
        ("a_new_status", "Giriş tamamlanamadı", "Yeniden dene"),
        ("captcha_required", "Giriş sayfası ek bir doğrulama istiyor", "Giriş sayfasını aç"),
    ]:
        page.service.answers["connect"] = {"ok": False, "status": status, "message": "teknik"}
        page.click("#btn-hero-connect")
        page.wait(CARD, [f"{title} | {button}"] * 2)
        page.service.push()
        page.wait(CARD, [f"{title} | {button}"] * 2)
    for status, title, button in [
        ("invalid_credentials", "Kimlik numarası veya şifre kabul edilmedi", "Bilgileri kontrol et"),
        ("other_device_connected", "Başka bir cihaz bağlı olabilir", "Bu bilgisayara geç"),
        ("decrypt_failed", "Kayıtlı bilgiler okunamıyor", "Bilgileri yeniden yaz"),
    ]:
        page.service.push(**SNAPSHOT)
        page.wait("document.querySelector('#hero-btn-label').textContent", "Bağlantıyı kontrol et")
        page.service.push(overall_status="portal_login_needed", portal=OFFLINE_PORTAL)
        page.wait(CARD, ["Giriş yapmanız gerekiyor | Bağlan"] * 2)
        page.service.answers["connect"] = {"ok": False, "status": status, "message": "teknik"}
        page.click("#btn-hero-connect")
        page.wait(CARD, [f"{title} | {button}"] * 2)
    page.service.answers.clear()
    page.clear_toasts()
    page.service.push(**SNAPSHOT)


DESCRIBE = "window.pulseStatus.describe(%s, %s)"


def _describe(page, changes, failure=""):
    return page.value(DESCRIBE % (json.dumps({**SNAPSHOT, **changes}), json.dumps(failure)))


@check
def cards_only_say_what_is_known(page):
    login = {"overall_status": "portal_login_needed", "portal": OFFLINE_PORTAL}
    logout = _describe(page, {**login, "autopilot": {"reason": "logout"}})
    assert "uygulama veya bilgisayar yeniden açılırsa" in logout["text"]
    other = _describe(page, {**login, "autopilot": {"reason": "other_device"}})
    assert "olabilir" in other["title"] and "otomatik bağlanma açık olabilir" in other["text"]

    waiting = _describe(page, {**login, "busy": True, "busy_message": "Giriş yapıldı, internet açılıyor…"})
    assert waiting["logout"] and waiting["title"] == "Lütfen bekleyin…"
    assert not _describe(page, {**login, "busy": True, "busy_message": "Deneniyor…"}).get("logout")

    survey = {**login, "autopilot": {"reason": "survey_required"}}
    assert "kendiliğinden gelmezse \"Anketi doldurdum" in _describe(page, survey)["text"]
    manual = _describe(page, {**survey, "settings": {**SNAPSHOT["settings"], "auto_pilot": False}})
    assert manual["title"] == "Yurt sizden bir anket istiyor" and manual["text"].endswith("sonra yeniden deneyin.")
    assert _describe(page, login, "survey_required")["title"] == "Giriş yapmanız gerekiyor"  # over by now

    denied = {"state": "location_denied", "connected": True, "ssid": ""}
    for status in ("offline", "online_non_gsb"):
        for failure in ("", "wifi_failed"):
            card = _describe(page, {"overall_status": status, "portal": OFFLINE_PORTAL, "wifi": denied}, failure)
            assert card["title"] == "Wi-Fi adı okunamıyor" and "Konum" in card["text"]
            assert card["pill"] != "Başka ağdasınız"

    dns = {**login, "overall_status": "offline", "dns_blocks_quota": True}
    for failure in ("unreachable", "error"):
        assert _describe(page, dns, failure)["action"] == "disableDns"
    assert _describe(page, dns, "ssl_error")["title"].startswith("Giriş sayfasının gerçek")

    for reachable, action, words in ((False, "refresh", "yanıt vermiyor"), (True, "connect", "açık bir oturum")):
        card = _describe(page, {"overall_status": "connected_no_portal",
                                "portal": {**OFFLINE_PORTAL, "reachable": reachable}})
        assert card["action"] == action and words in card["text"]

    page.service.push(**{**SNAPSHOT, "overall_status": "offline", "portal": OFFLINE_PORTAL, "wifi": denied})
    page.wait("document.querySelector('#wifi-ssid').textContent", "Wi-Fi adı okunamıyor")
    page.service.push(**SNAPSHOT)


@check
def a_manual_refresh_forgets_the_last_failure(page):
    page.service.push(**{**SNAPSHOT, "overall_status": "portal_login_needed", "portal": OFFLINE_PORTAL})
    page.wait("document.querySelector('#hero-btn-label').textContent", "Bağlan")
    page.service.answers["connect"] = {"ok": False, "status": "other_device_connected", "message": "teknik"}
    page.click("#btn-hero-connect")
    page.wait("document.querySelector('#hero-btn-label').textContent", "Bu bilgisayara geç")
    page.click("#btn-refresh")
    page.wait("document.querySelector('#hero-btn-label').textContent", "Bağlan")
    page.service.push(overall_status="connected_no_portal")
    page.wait("document.querySelector('#hero-btn-label').textContent", "Kotayı yenile")
    page.service.data["autopilot"] = {"alive": True, "reason": "survey_required"}
    page.click("#btn-hero-connect")
    page.wait_toast("Yurt sizden bir anket istiyor")
    page.service.answers.clear()
    page.clear_toasts()
    page.service.push(**SNAPSHOT)


@check
def an_incomplete_account_is_marked_in_the_page(page):
    """Nit 10"""
    calls = len(page.service.calls)
    page.click("#btn-add-account")
    page.click("#btn-acc-save")
    page.wait("document.activeElement.id", "acc-tc")
    assert page.value("document.querySelector('#acc-tc-err').checkVisibility()")
    assert len(page.service.calls) == calls
    page.click("#btn-acc-cancel")


@check
def nothing_is_cut_off_or_too_small(page):
    """At the minimum window size: no text under 13px, no control under 36px, nothing outside the window."""
    from System.Drawing import Size

    def resize(width, height):
        scale = page.host.window._win.native._scale
        page.form.Size = Size(int(width * scale), int(height * scale))

    page.on_gui(lambda: resize(840, 600))
    for mode, views in (("simple", ["dashboard"]), ("advanced", ["dashboard", "modems", "dns", "accounts", "settings", "logs"])):
        page.service.push(settings={**SNAPSHOT["settings"], "ui_mode": mode})
        page.wait("document.documentElement.dataset.mode", mode)
        for view in views:
            page.click(f".nav-btn[data-view='{view}']")
            assert page.value(LAYOUT_FAULTS) == [], (mode, view)
        page.click(".nav-btn[data-view='dashboard']")
        page.service.push(overall_status="portal_login_needed", portal=OFFLINE_PORTAL, autopilot={"reason": "survey_required"})
        page.wait(CARD, ["Yurt sizden bir anket istiyor | Anketi tarayıcıda aç"] * 2)
        assert page.value(LAYOUT_FAULTS) == [], (mode, "survey")
        page.service.push(**SNAPSHOT)
    page.click(".nav-btn[data-view='dashboard']")
    page.on_gui(lambda: resize(1100, 740))


TOUR_STEP = "document.querySelector('#tour-dialog').open ? document.querySelector('#tour-progress').textContent : null"
TOUR_TITLE = "document.querySelector('#tour-title').textContent"
TOUR_PLACE = """(() => {
  const card = document.querySelector('#tour-card').getBoundingClientRect();
  const ring = document.querySelector('#tour-ring').getBoundingClientRect();
  const inside = (r) => r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight;
  const apart = card.right <= ring.left || card.left >= ring.right || card.bottom <= ring.top || card.top >= ring.bottom;
  return [inside(card), inside(ring), apart];
})()"""


@check
def tutorial_starts_once_on_a_first_run(page):
    first_run = {"tutorial_done": False, "ui_mode": "simple"}
    page.service.push(**{**SNAPSHOT, "overall_status": "portal_login_needed", "portal": OFFLINE_PORTAL, "accounts": [],
                         "settings": {**SNAPSHOT["settings"], **first_run}})
    page.wait(TOUR_STEP, "Adım 1 / 6")
    assert page.value(TOUR_TITLE) == "Önce hesabınızı ekleyin"
    assert page.value("document.activeElement.id") == "btn-tour-next"
    calls = len(page.service.calls)
    page.click("#btn-tour-next")
    page.wait(TOUR_STEP, "Adım 2 / 6")
    page.click("#btn-tour-close")
    page.wait(TOUR_STEP, None)
    page.service.push()  # still says tutorial_done: false
    time.sleep(0.2)
    assert page.value(TOUR_STEP) is None
    assert page.service.calls[calls:] == [("update_settings", {"tutorial_done": True})]


@check
def tutorial_fits_every_step_in_both_modes(page):
    """At the minimum size; it only shows the controls and never uses them."""
    from System.Drawing import Size

    scale = page.host.window._win.native._scale

    def resize(width, height):
        page.form.Size = Size(int(width * scale), int(height * scale))

    page.on_gui(lambda: resize(840, 600))
    login = {"overall_status": "portal_login_needed", "portal": OFFLINE_PORTAL}
    for mode, opener in (("simple", "#simple-help [data-tour]"), ("advanced", "#btn-tour-restart")):
        for changes in ({}, login, {**login, "accounts": []}):
            page.service.push(**{**SNAPSHOT, **changes, "settings": {**SNAPSHOT["settings"], "ui_mode": mode}})
            page.wait("document.documentElement.dataset.mode", mode)
            page.click(".nav-btn[data-view='settings']")
            calls = len(page.service.calls)
            page.click(opener)
            titles = set()
            for step in range(1, 7):
                page.wait(TOUR_STEP, f"Adım {step} / 6")
                page.wait(TOUR_PLACE, [True, True, True])
                assert page.value(LAYOUT_FAULTS) == [], (mode, step)
                titles.add(page.value(TOUR_TITLE))
                page.click("#btn-tour-next")
            page.wait(TOUR_STEP, None)
            assert len(titles) == 6 and len(page.service.calls) == calls
            assert ("Hesabınız kayıtlı" in titles) == ("accounts" not in changes)
    page.on_gui(lambda: resize(1100, 740))
    page.service.push(**SNAPSHOT)


@check
def tutorial_tells_the_truth_for_each_policy(page):
    texts = "document.querySelector('#tour-list').textContent"
    for policy, words in (("never", "ona dokunulmaz"), ("ask", "size sorulur"), ("auto", "Telefonunuzun interneti kesilir")):
        page.service.push(**{**SNAPSHOT, "settings": {**SNAPSHOT["settings"], "other_device_policy": policy}})
        page.click("#btn-tour-restart")
        for step in (2, 3, 4):
            page.click("#btn-tour-next")
            page.wait(TOUR_STEP, f"Adım {step} / 6")
        assert words in page.value(texts), policy
        page.click("#btn-tour-next")
        page.wait(TOUR_STEP, "Adım 5 / 6")
        assert "uygulama veya bilgisayar yeniden açılırsa" in page.value("document.querySelector('#tour-text').textContent")
        page.click("#btn-tour-close")
    page.service.push(**SNAPSHOT)


@check
def tutorial_gives_way_to_other_dialogs_and_resumes(page):
    page.click("#btn-tour-restart")
    page.click("#btn-tour-next")
    page.click("#btn-tour-next")
    page.wait(TOUR_STEP, "Adım 3 / 6")
    page.service.push(pending_kick={"device_summary": "Telefon", "source": "user", "created_at": 1})
    page.wait("document.querySelector('#kick-dialog').open")
    page.wait("[document.querySelector('#tour-dialog').open, document.activeElement.id]", [False, "btn-kick-cancel"])
    page.service.data["pending_kick"] = None
    page.click("#btn-kick-cancel")
    page.wait(TOUR_STEP, "Adım 3 / 6")
    page.click("#btn-tour-close")

    page.service.push(accounts=[])
    page.wait("document.querySelector('#nav-account-count').textContent", "0")
    page.click("#btn-tour-restart")
    page.wait(TOUR_TITLE, "Önce hesabınızı ekleyin")
    page.click("#btn-tour-account")
    page.wait("[document.querySelector('#tour-dialog').open, document.querySelector('#account-dialog').open]", [False, True])
    page.click("#btn-acc-cancel")
    page.wait(TOUR_STEP, "Adım 1 / 6")
    page.click("#btn-tour-account")
    page.service.push(accounts=ACCOUNTS)  # saved
    page.wait("document.querySelector('#nav-account-count').textContent", "2")
    page.click("#btn-acc-cancel")
    page.wait(TOUR_STEP, "Adım 2 / 6")
    page.click("#btn-tour-close")
    page.clear_toasts()


@check
def tutorial_works_with_the_keyboard(page):
    page.host.show()
    page.on_gui(lambda: page.form.browser.webview.Focus())
    page.click("#btn-tour-restart")
    page.wait(TOUR_STEP, "Adım 1 / 6")
    page.press("Enter")
    page.wait(TOUR_STEP, "Adım 2 / 6")
    page.press("ArrowRight")
    page.wait(TOUR_STEP, "Adım 3 / 6")
    page.press("ArrowLeft")
    page.wait(TOUR_STEP, "Adım 2 / 6")
    for _ in range(5):
        page.press("Tab")
        assert page.value("document.activeElement === document.body || !!document.activeElement.closest('#tour-dialog')")
    page.press("Escape")
    page.wait(TOUR_STEP, None)
    page.click("#btn-tour-restart")
    page.wait(TOUR_STEP, "Adım 1 / 6")
    page.js("document.querySelector('#tour-dialog').close(); window.__pulseEvent('state', %s);" % json.dumps(page.service.snapshot()))
    page.wait(TOUR_STEP, None)
    page.service.push()
    time.sleep(0.2)
    assert page.value(TOUR_STEP) is None


@check
def kick_tick_survives_state_updates(page):
    kick = {"device_summary": "Telefon", "source": "user", "created_at": 1}
    page.service.push(pending_kick=kick)
    page.wait("document.querySelector('#kick-dialog').open")
    page.click("#kick-remember-auto")
    page.service.push(pending_kick={**kick, "device_summary": "Tablet"})
    page.wait("document.querySelector('#kick-device-summary').textContent", "Tablet")
    assert page.value("document.querySelector('#kick-remember-auto').checked")
    page.service.data["pending_kick"] = None
    page.click("#btn-kick-confirm")
    page.wait("document.querySelector('#kick-dialog').open", False)
    page.wait("[...document.querySelectorAll('.toast-item span')].some((s) => s.textContent === 'İnternete bağlandınız.')")
    assert ("resolve_kick", True, True) in page.service.calls
    page.service.push(pending_kick=kick)
    page.wait("document.querySelector('#kick-dialog').open")
    assert not page.value("document.querySelector('#kick-remember-auto').checked")
    page.service.data["pending_kick"] = None
    page.click("#btn-kick-cancel")


@check
def lists_are_rendered_only_on_change(page):
    page.js("""for (const id of ['accounts-grid', 'simple-account-select', 'dns-presets-grid'])
                 document.getElementById(id).firstElementChild.__kept = true;""")
    kept = "['accounts-grid', 'simple-account-select', 'dns-presets-grid'].map((id) => !!document.getElementById(id).firstElementChild.__kept)"
    page.service.push(overall_status="offline", portal=OFFLINE_PORTAL)
    page.wait("document.querySelector('#global-status-pill').textContent", "Bağlantı yok")
    assert page.value(kept) == [True, True, True]
    second_active = [{**a, "is_active": a["id"] == "a2"} for a in ACCOUNTS]
    page.service.push(accounts=second_active, dns={**DNS, "preset_id": "cloudflare"})
    page.wait(kept, [False, False, False])
    assert page.value("document.querySelector('#simple-account-select').value") == "a2"


BANNER = """['#message-title', '#btn-dismiss-notice', '#btn-import-legacy-banner'].map((s) => {
  const e = document.querySelector(s); return e.checkVisibility() ? e.textContent : ''; })"""


@check
def the_banner_shows_the_most_important_message(page):
    old = [{"suggested_label": "Eski", "path": "x", "tc_masked": "100******46"}]
    page.service.push(accounts=[], legacy_configs=old, notice="Kopyalandı.", other_app_running=True)
    page.wait(BANNER, ["Diğer GSB Pulse uygulaması da açık", "", ""])
    page.service.push(other_app_running=False)
    page.wait(BANNER, ["Bu bilgisayarda eski bir GSB Pulse bulundu", "Tamam", ""])
    assert page.value("document.querySelector('#message-text').textContent") == "Kopyalandı."
    page.click("#btn-dismiss-notice")
    page.service.push(notice="")
    assert ("dismiss_notice",) in page.service.calls
    page.wait(BANNER, ["Bu bilgisayarda eski bir GSB hesabı bulundu", "", "Hesabı al"])
    page.service.push(accounts=ACCOUNTS, legacy_configs=[])
    page.wait(BANNER, ["", "", ""])


@check
def the_download_page_is_offered_only_for_a_new_version(page):
    hidden = "document.querySelector('#btn-open-release').classList.contains('hidden')"
    for has_update in (True, False):
        page.service.answers["check_updates"] = {"ok": True, "has_update": has_update, "message": "bakıldı"}
        page.click_when("#btn-check-updates")
        page.wait(hidden, not has_update)
    page.clear_toasts()


@check
def dead_loop_is_not_shown_as_watching(page):
    page.wait("document.querySelector('#sidebar-autopilot-text').textContent", "Açık")
    page.service.push(autopilot={"alive": False})
    page.wait("document.querySelector('#sidebar-autopilot-text').textContent", "Şu an çalışmıyor")
    assert page.value("document.querySelector('#quick-autopilot-toggle').checked")
    page.service.push(autopilot={"alive": True})


@check
def tls_row_saves_the_new_setting(page):
    page.click("#setting-tls-fallback")
    page.wait("[...document.querySelectorAll('.toast-item span')].some((s) => s.textContent.startsWith('Yedek sertifika'))")
    assert ("update_settings", {"tls_chain_fallback": False}) in page.service.calls


@check
def log_view_stays_at_300_rows(page):
    page.service.emit("log", {"ts": "00:00:01", "level": "warn", "message": "<i>yeni</i>"})
    page.wait("document.querySelector('#log-console').lastElementChild.querySelector('.log-msg').textContent", "<i>yeni</i>")
    assert page.value("document.querySelectorAll('.log-row').length") == 300


@check
def close_goes_to_tray_and_pauses_updates(page):
    page.host.show()
    assert page.visible and page.service.visible[-1] is True
    page.on_gui(lambda: page.form.Close())
    assert not page.visible and page.service.visible[-1] is False
    page.service.push(overall_status="connected")
    time.sleep(0.3)
    assert page.value("document.querySelector('#global-status-pill').textContent") == "Bağlantı yok"

    second = SingleInstance(page.host.test_instance_name)
    assert not second.acquire()
    page.wait("document.querySelector('#global-status-pill').textContent", "Bağlı")
    assert page.visible and page.service.visible[-1] is True


@check
def minimize_pauses_and_restore_resumes(page):
    """A maximized window comes back maximized."""
    from System.Windows.Forms import FormWindowState

    def set_state(state):
        page.form.WindowState = state

    page.on_gui(lambda: set_state(FormWindowState.Maximized))
    page.on_gui(lambda: set_state(FormWindowState.Minimized))
    assert page.service.visible[-1] is False
    page.host.show()
    assert page.service.visible[-1] is True
    assert page.on_gui(lambda: str(page.form.WindowState)) == "Maximized"


@check
def session_end_is_not_refused(page):
    """Windows asks with WM_QUERYENDSESSION; an aborted shutdown leaves the app running."""
    handle = page.on_gui(lambda: page.form.Handle.ToInt64())
    send = ctypes.WinDLL("user32").SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    assert send(handle, 0x0011, 0, 0) == 1
    assert page.visible
    assert not page.host._quitting


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    outcomes = {}

    def drive(page):
        outcomes["hidden at start"] = not page.visible
        page.host.show()
        for function in CHECKS:
            try:
                function(page)
                outcomes[function.__name__] = None
            except BaseException:
                outcomes[function.__name__] = traceback.format_exc()

    host = run_window(FakeService, tmp_path_factory.mktemp("data"), drive, minimized=True)
    outcomes["service stopped"] = host.service.stopped.is_set()
    return outcomes


@pytest.mark.parametrize("name", [function.__name__ for function in CHECKS])
def test_window(results, name):
    assert results[name] is None, results[name]


def test_minimized_start_and_clean_quit(results):
    assert results["hidden at start"]
    assert results["service stopped"]
