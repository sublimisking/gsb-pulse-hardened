"""Entry point: wires the service, window, bridge, tray and single instance together."""

from __future__ import annotations

import ctypes
import logging
import os
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

from host.bridge import build_bridge
from host.instance import SingleInstance
from host.tray import TrayController
from host.window import MainWindow, UiPump
from pulse.portal.client import BASE_URL
from pulse.system import paths
from pulse.system.autostart import Autostart

logger = logging.getLogger("pulse.host")

_ISSUES_URL = "https://github.com/UruxUs/gsb-pulse/issues/new"
_REPAINT = "requestAnimationFrame(() => window.dispatchEvent(new Event('resize')));"


def resource(relative: str) -> Path:
    return Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent.parent) / relative


def _run_elevated(program: str, parameters: str) -> bool:
    execute = ctypes.WinDLL("shell32").ShellExecuteW
    execute.restype = ctypes.c_void_p
    return (execute(None, "runas", program, parameters, None, 1) or 0) > 32


def _is_admin() -> bool:
    return bool(ctypes.WinDLL("shell32").IsUserAnAdmin())


def _in_background(call: Callable[[], Any]) -> Callable[[], None]:
    return lambda: threading.Thread(target=call, daemon=True).start()


class Host:
    def __init__(
        self,
        service_factory: Callable[..., Any],
        instance: SingleInstance,
        *,
        minimized: bool = False,
        data_dir: Path | None = None,
        open_url: Callable[[str], Any] = webbrowser.open,
        popen: Callable[[str], Any] = subprocess.Popen,
        run_elevated: Callable[[str, str], bool] = _run_elevated,
        is_admin: Callable[[], bool] = _is_admin,
    ) -> None:
        self._instance = instance
        self._open_url = open_url
        self._popen = popen
        self._run_elevated = run_elevated
        self._is_admin = is_admin
        self._quitting = False
        self._visible = not minimized
        self.pump = UiPump(lambda script: self.window.run_js(script))
        self.pump.set_visible(self._visible)
        self.tray = TrayController(
            on_show=_in_background(self.show),
            on_connect=_in_background(lambda: self.service.connect()),
            on_disconnect=_in_background(lambda: self.service.disconnect()),
            on_toggle_warp=_in_background(lambda: self.service.toggle_warp()),
            on_quit=_in_background(self.quit),
        )
        self.service = service_factory(self.emit, data_dir=data_dir)
        self.service.set_ui_visible(self._visible)
        functions = build_bridge(self.service, {
            "request_admin_relaunch": self.request_admin_relaunch,
            "open_portal_browser": self.open_portal_browser,
            "open_feedback_page": self.open_feedback_page,
            "show_log_file": self.show_log_file,
        })
        self.window = MainWindow(
            resource("ui/index.html"),
            functions,
            hidden=minimized,
            may_close=self._may_close,
            on_visibility=self._on_visibility,
            on_loaded=self._on_loaded,
        )

    def run(self) -> None:
        try:
            self.tray.start()
            self.service.start()
            self._instance.listen(self.show)
            self.window.start()
        except BaseException:
            logger.critical("Uygulama çöktü", exc_info=True)  # before service.stop() closes the log
            raise
        finally:
            self._quitting = True
            try:
                self.pump.close()
                self.tray.stop()
            finally:
                try:
                    self.service.stop()
                except BaseException:
                    logger.critical("Kapanış sırasında hata", exc_info=True)
                    raise
                finally:
                    self._instance.release()

    def show(self) -> None:
        if self._quitting or not self.window.wait_shown(20):
            return
        try:
            self.window.show()
            threading.Timer(0.12, self.window.run_js, [_REPAINT]).start()
        except Exception:
            logger.exception("Pencere gösterilemedi")

    def quit(self) -> None:
        self._quitting = True
        self.tray.stop()
        self.window.close()

    # ── Events from the service ─────────────────────────────────────────────

    def emit(self, event_type: str, payload: Any) -> None:
        if event_type == "state":
            self.tray.update(payload)
        elif event_type == "kick_prompt":
            _in_background(lambda: self._prompt_kick(payload))()
            return
        elif event_type == "notify" and self._setting("notifications"):
            self.tray.notify(payload.get("title", "GSB Pulse"), payload.get("message", ""))
        self.pump.put(event_type, payload)

    def _prompt_kick(self, payload: Any) -> None:
        if self._setting("notifications"):
            self.tray.notify("Başka bir cihazınız bağlı", "Bu bilgisayara geçmek isteyip istemediğinizi pencerede seçin.")
        self.show()
        self.pump.put("kick_prompt", payload)

    def _setting(self, key: str) -> bool:
        return bool(self.service.snapshot()["settings"].get(key, True))

    # ── Window events ───────────────────────────────────────────────────────

    def _may_close(self, session_ending: bool) -> bool:
        if session_ending or self._quitting:
            return True
        if self._setting("minimize_to_tray"):
            return False
        self._quitting = True
        return True

    def _on_visibility(self, visible: bool) -> None:
        if visible == self._visible:
            return
        self._visible = visible
        self.pump.set_visible(visible)
        self.service.set_ui_visible(visible)
        if visible:
            self.pump.put("state", self.service.snapshot())

    def _on_loaded(self) -> None:
        self.pump.set_loaded()
        self.pump.put("state", self.service.snapshot())

    # ── Bridge functions owned by the host ──────────────────────────────────

    def request_admin_relaunch(self) -> dict[str, Any]:
        if self._is_admin():
            return {"ok": True, "message": "Uygulama zaten yönetici olarak çalışıyor."}
        parameters = "" if getattr(sys, "frozen", False) else f'"{Path(sys.argv[0]).resolve()}"'
        self._instance.announce_handover()
        # The one-file EXE: the new process must unpack itself, not reuse the folder this one deletes on exit.
        os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        if not self._run_elevated(sys.executable, parameters):
            self._instance.cancel_handover()
            return {"ok": False, "message": "Windows izni verilmedi, uygulama eskisi gibi çalışıyor."}
        threading.Timer(0.4, self.quit).start()  # lets this answer reach the page
        return {"ok": True, "message": "Uygulama yönetici olarak yeniden açılıyor…"}

    def open_portal_browser(self) -> bool:
        self._open_url(BASE_URL)
        return True

    def open_feedback_page(self) -> bool:
        title = f"[Masaüstü v{self.service.snapshot()['app_version']}] Geri Bildirim / Sorun Bildirimi"
        body = (
            "### Yaşadığınız Sorun veya Öneri\n"
            "(Kısaca açıklayın)\n\n"
            "### Teknik Bilgi (Şifresiz / Kişisel Veri İçermez)\n"
            "```\n"
            f"{self.service.get_sanitized_diagnostics()}\n"
            "```\n"
        )
        self._open_url(f"{_ISSUES_URL}?title={quote(title)}&body={quote(body)}")
        return True

    def show_log_file(self) -> dict[str, Any]:
        path = Path(self.service.log_path())
        if not path.is_file():
            return {"ok": False, "message": "Kayıt dosyası henüz oluşmadı."}
        # Explorer has its own command line syntax: only the path is quoted, not the whole argument.
        self._popen(f'"{paths.system_dir().parent / "explorer.exe"}" /select,"{path}"')
        return {"ok": True, "message": ""}


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if "--restore-dns" in arguments:
        return _restore_dns()
    instance = SingleInstance()
    if not instance.acquire():
        return 0
    from pulse.service import Service

    Autostart().repair()
    try:
        host = Host(Service, instance, minimized="--minimized" in arguments)
    except Exception:
        logger.critical("Uygulama başlatılamadı", exc_info=True)
        raise
    host.run()  # logs its own crashes
    return 0


def _restore_dns() -> int:
    from pulse.service import DNS_STATE_FILE
    from pulse.system.dns import restore_dns_entry

    try:
        return restore_dns_entry(paths.data_dir() / DNS_STATE_FILE)
    except Exception:
        return 1
