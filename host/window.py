"""The WebView2 window, locked to the bundled page, and the queue that feeds it."""

from __future__ import annotations

import ctypes
import json
import logging
import threading
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import webview

from pulse.version import APP_NAME

logger = logging.getLogger("pulse.host")

_SW_RESTORE = 9
_REDRAW = 0x0001 | 0x0100 | 0x0080  # invalidate, update now, all children


def same_page(uri: str, page: str) -> bool:
    return unquote(uri).casefold() == unquote(page).casefold()


def _refuse_new_window(_sender: Any, args: Any) -> None:
    args.set_Handled(True)


class MainWindow:
    def __init__(
        self,
        index: Path,
        functions: dict[str, Callable[..., Any]],
        *,
        hidden: bool,
        may_close: Callable[[bool], bool],
        on_visibility: Callable[[bool], None],
        on_loaded: Callable[[], None],
    ) -> None:
        self._page = index.as_uri()  # a file URL: pywebview then starts no local HTTP server
        self._may_close = may_close
        self._on_visibility = on_visibility
        webview.settings["ALLOW_FILE_URLS"] = False
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = False
        self._win = webview.create_window(
            title=APP_NAME,
            url=self._page,
            width=1100,
            height=740,
            min_size=(840, 600),
            background_color="#1b1f23",
            hidden=hidden,
            text_select=True,  # otherwise pywebview injects a <style>, which the CSP forbids; styles.css has the rule
        )
        self._win.expose(*functions.values())
        self._win.events.before_show += self._lock
        self._win.events.loaded += on_loaded

    def _lock(self) -> None:
        """Runs on the GUI thread before the page is loaded. If it fails, the page never loads."""
        try:
            form = self._win.native
            form.browser.on_new_window_request = _refuse_new_window
            form.browser.webview.AllowExternalDrop = False
            form.browser.webview.NavigationStarting += self._on_navigation
            form.browser.webview.NavigationCompleted -= form.browser.on_navigation_completed
            form.browser.webview.NavigationCompleted += self._on_navigation_completed
            form.FormClosing += self._on_form_closing
            form.Resize += self._sync_visibility
            form.VisibleChanged += self._sync_visibility
        except Exception:
            logger.critical("Pencere güvenli hale getirilemedi; uygulama kapanıyor", exc_info=True)
            self._win.real_url = None
            threading.Thread(target=self.close, daemon=True).start()

    def _on_navigation(self, _sender: Any, args: Any) -> None:
        if not same_page(str(args.Uri), self._page):
            args.Cancel = True
            logger.warning("Sayfa dışına gezinme engellendi")

    def _on_navigation_completed(self, sender: Any, args: Any) -> None:
        if args.IsSuccess:  # pywebview would inject its bridge again after a blocked one and lose pending answers
            self._win.native.browser.on_navigation_completed(sender, args)

    def _on_form_closing(self, form: Any, args: Any) -> None:
        if not self._may_close(str(args.CloseReason) == "WindowsShutDown"):
            args.Cancel = True
            form.Hide()

    def _sync_visibility(self, form: Any, _args: Any) -> None:
        self._on_visibility(form.Visible and str(form.WindowState) != "Minimized")

    def start(self) -> None:
        webview.start(gui="edgechromium", debug=False)

    def run_js(self, script: str) -> Any:
        return self._win.run_js(script)

    def show(self) -> None:
        from System import Action  # available once pywebview has loaded .NET

        user32 = ctypes.WinDLL("user32")
        form = self._win.native

        def bring_to_front() -> None:
            form.Show()
            hwnd = wintypes.HWND(form.Handle.ToInt64())
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, _SW_RESTORE)  # back to maximized if it was maximized
            form.Activate()
            user32.SetForegroundWindow(hwnd)
            user32.RedrawWindow(hwnd, None, None, _REDRAW)  # WebView2 can stay grey after a restore

        form.Invoke(Action(bring_to_front))

    def wait_shown(self, timeout: float) -> bool:
        return self._win.events.shown.wait(timeout)

    def close(self) -> None:
        self._win.destroy()


class UiPump:
    """Sends events to the page from one thread; nothing is kept while the page cannot be seen."""

    def __init__(self, run_js: Callable[[str], Any]) -> None:
        self._run_js = run_js
        self._changed = threading.Condition()
        self._latest: dict[str, Any] = {}
        self._queue: list[tuple[str, Any]] = []
        self._loaded = False
        self._visible = False
        self._closed = False
        threading.Thread(target=self._run, daemon=True, name="pulse-ui-push").start()

    def put(self, event_type: str, payload: Any) -> None:
        with self._changed:
            if not (self._loaded and self._visible):
                return
            if event_type in ("state", "bandwidth"):
                self._latest[event_type] = payload
            else:
                self._queue.append((event_type, payload))
            self._changed.notify()

    def set_loaded(self) -> None:
        with self._changed:
            self._loaded = True

    def set_visible(self, visible: bool) -> None:
        with self._changed:
            self._visible = visible
            if not visible:
                self._latest.clear()
                self._queue.clear()

    def close(self) -> None:
        with self._changed:
            self._closed = True
            self._changed.notify()

    def _run(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._closed or self._latest or self._queue)
                if self._closed:
                    return
                events = self._queue + sorted(self._latest.items(), reverse=True)  # state before bandwidth
                self._queue, self._latest = [], {}
            for event_type, payload in events:
                try:
                    arguments = f"{json.dumps(event_type)}, {json.dumps(payload)}"
                    self._run_js(f"window.__pulseEvent && window.__pulseEvent({arguments});")
                except Exception:
                    logger.exception("Arayüz olayı gönderilemedi (%s)", event_type)
