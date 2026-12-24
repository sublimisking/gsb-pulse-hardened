"""The host and page with the real service: fake PC, real portal client against the fake portal, real threads."""

from __future__ import annotations

import time
from types import SimpleNamespace

from window_driver import run_window

from tests.engine.engine_fakes import DormClient, World
from tests.fakeportal import OWNER, PASSWORD, TC, FakePortal

REAL_TIME = SimpleNamespace(clock=time.time, sleep=time.sleep)
PILL = "document.querySelector('#global-status-pill').textContent"
TITLE = "document.querySelector('#hero-title').textContent"


def test_a_day_with_the_app(tmp_path):
    worlds = []

    def make_service(emit, *, data_dir):
        world = World(data_dir, lambda _: DormClient(portal, REAL_TIME, lambda: False), inline=False)
        world.events = SimpleNamespace(append=lambda event: emit(*event))
        world.probes.answer = lambda: "online" if "this" in portal.sessions else "captive"
        worlds.append(world)
        return world.service

    def drive(page):
        # First start: Connect asks for an account.
        page.wait(PILL, "Giriş gerekli")
        page.click_when("#btn-hero-connect")
        page.wait("document.querySelector('#account-dialog').open")
        page.js(f"""document.querySelector('#acc-label').value = 'Ana Hesap';
                    document.querySelector('#acc-tc').value = '{TC}';
                    document.querySelector('#acc-pw').value = '{PASSWORD}';""")
        page.click("#btn-acc-save")
        page.wait("document.querySelector('#account-dialog').open", False)
        page.wait("document.querySelectorAll('.account-card').length", 1)

        def connect():
            page.click_when("#btn-hero-connect")

        connect()  # or Auto-Pilot was faster; both end here
        page.wait(PILL, "Bağlı", 20)
        page.wait("document.querySelector('#meta-owner').textContent", OWNER)
        page.wait("document.querySelector('#primary-rem-gb').textContent", "20,1")
        page.wait("document.querySelector('#social-pkg-pct').textContent", "%89 kaldı")

        # The phone takes the session; this PC asks before taking it back.
        portal.login_device("telefon")
        page.click("#btn-refresh")
        page.wait(PILL, "Giriş gerekli")
        connect()
        page.wait("document.querySelector('#kick-dialog').open", timeout=20)
        assert page.value("document.querySelector('#kick-device-summary').textContent.includes('10.22.4.18')")
        assert portal.kicks == 0
        page.click("#btn-kick-confirm")
        page.wait(PILL, "Bağlı", 20)
        assert portal.kicks == 1 and list(portal.sessions) == ["this"]

        # Logout pauses Auto-Pilot; the main button offers a normal connect.
        page.click_when("#btn-hero-disconnect")
        page.wait(TITLE, "Oturum kapalı")
        assert portal.sessions == {}
        page.wait("document.querySelector('#btn-hero-connect').disabled", False)
        page.click("#btn-hero-connect")
        page.wait(PILL, "Bağlı", 20)
        assert portal.kicks == 1

        # Hidden: nothing is sent; shown again: up to date.
        page.on_gui(lambda: page.form.Close())
        assert not page.visible and worlds[0].engine.visible is False
        worlds[0].service.disconnect()
        time.sleep(0.3)
        assert page.value(PILL) == "Bağlı"
        page.host.show()
        assert page.visible
        page.wait(PILL, "Giriş gerekli")

        # A wrong password is reported once and Auto-Pilot stops.
        page.click("[data-edit-acc]")
        page.js("document.querySelector('#acc-pw').value = 'yanlis-sifre';")
        page.click("#btn-acc-save")
        page.wait("document.querySelector('#account-dialog').open", False)
        page.clear_toasts()
        posts = portal.credential_posts
        connect()
        page.wait(TITLE, "Kimlik numarası veya şifre yanlış", 20)
        page.wait("!!document.querySelector('.toast-item.error')")
        assert portal.credential_posts == posts + 1
        page.click("#btn-hero-connect")
        page.wait("document.querySelector('#account-dialog').open && !!document.querySelector('#acc-edit-id').value")
        page.click("#btn-acc-cancel")

        # Diagnostics (not into the real clipboard) and the log.
        page.js("navigator.clipboard.writeText = async (text) => { window.__copied = text; };")
        page.click("#btn-copy-diag")
        page.wait("(window.__copied || '').startsWith('Uygulama: GSB Pulse Hardened')")
        page.click("[data-view='logs']")
        page.wait("document.querySelector('#log-console').textContent.includes('GSB Pulse Hardened başlatıldı')")
        shown = page.value("window.__copied + document.querySelector('#log-console').textContent")
        written = worlds[0].service.log_path().read_text(encoding="utf-8")
        for secret in (TC, PASSWORD, "yanlis-sifre", OWNER, "Ana Hesap"):
            assert secret not in shown and secret not in written
        assert "arayüz isteği" not in written.lower() and "Traceback" not in written

    with FakePortal(clock=time.time) as portal:
        host = run_window(make_service, tmp_path, drive)
    assert portal.errors == [] and portal.violations == []
    assert not worlds[0].engine.running()
    assert host.window._win.native.IsDisposed
