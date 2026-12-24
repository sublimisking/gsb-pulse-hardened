"""Drives the real WebView2 window from a test."""

from __future__ import annotations

import json
import threading
import time
import traceback

from host.app import Host
from host.instance import SingleInstance


class Page:
    def __init__(self, host):
        self.host = host
        self.service = host.service
        self.form = host.window._win.native

    def js(self, expression):
        result = self.host.window.run_js(f"JSON.stringify((() => {{ {expression} }})() ?? null)")
        return json.loads(result) if isinstance(result, str) else result

    def value(self, expression):
        return self.js(f"return {expression};")

    def wait(self, expression, expected=True, timeout=10):
        deadline = time.monotonic() + timeout
        while (value := self.value(expression)) != expected and time.monotonic() < deadline:
            time.sleep(0.03)
        assert value == expected, expression

    def click(self, selector):
        self.js(f"document.querySelector({json.dumps(selector)}).click();")

    def on_gui(self, call):
        from System import Func, Object

        return self.form.Invoke(Func[Object](call))

    def core(self, call):
        return self.on_gui(lambda: call(self.form.browser.webview.CoreWebView2))

    def press(self, key):
        """A real key press, not a script event."""
        code = {"Escape": 27, "Tab": 9, "Enter": 13, "ArrowRight": 39, "ArrowLeft": 37}[key]
        for kind in ("keyDown", "keyUp"):
            event = {"type": kind, "key": key, "code": key, "windowsVirtualKeyCode": code}
            if key == "Enter" and kind == "keyDown":
                event["text"] = "\r"
            self.core(lambda core: core.CallDevToolsProtocolMethodAsync("Input.dispatchKeyEvent", json.dumps(event)))

    def click_when(self, selector):
        self.wait(f"!!document.querySelector({json.dumps(selector)}) && !document.querySelector({json.dumps(selector)}).disabled")
        self.click(selector)

    def wait_toast(self, text):
        self.wait(f"[...document.querySelectorAll('.toast-item span')].some((s) => s.textContent.includes({json.dumps(text)}))")

    def clear_toasts(self):
        self.js("document.querySelectorAll('.toast-item').forEach((t) => t.remove());")

    @property
    def visible(self):
        return self.on_gui(lambda: self.form.Visible)


def run_window(service_factory, data_dir, drive, **options):
    """Runs the real host with its own instance name and without a tray icon; `drive(page)` gets a loaded page."""
    name = f"GSBPulse_Test_{time.time_ns()}"
    instance = SingleInstance(name)
    assert instance.acquire()
    host = Host(service_factory, instance, data_dir=data_dir, **options)
    host.test_instance_name = name
    host.tray.start = lambda: None
    failures = []

    def run():
        try:
            assert host.window.wait_shown(20)
            assert host.window._win.events.loaded.wait(20)
            page = Page(host)
            page.wait("document.readyState", "complete")
            drive(page)
        except BaseException:
            failures.append(traceback.format_exc())
        finally:
            host.quit()

    threading.Thread(target=run, daemon=True).start()
    host.run()
    assert not failures, failures[0]
    return host
