"""Entry point: wires the service, window, bridge, tray and single instance together."""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from host.bridge import build_bridge
from host.instance import SingleInstance
from host.tray import TrayController
from host.window import MainWindow, UiPump
from pulse.portal.client import BASE_URL
from pulse.system import paths
from pulse.system.autostart import Autostart
from pulse.update import RELEASES_URL
from pulse.version import APP_NAME, REPOSITORY, __version__, windows_name

logger = logging.getLogger("pulse.host")

_ISSUES_URL = f"https://github.com/{REPOSITORY}/issues/new"
_REPAINT = "requestAnimationFrame(() => window.dispatchEvent(new Event('resize')));"


def resource(relative: str) -> Path:
    return Path(getattr(sys, "_MEIPASS", None) or Path(__file__).resolve().parent.parent) / relative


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
        app_dir: Path | None = None,
    ) -> None:
        self._instance = instance
        self._open_url = open_url
        self._popen = popen
        self._app_dir = app_dir or Path(sys.executable).parent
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
            "open_portal_browser": self.open_portal_browser,
            "open_feedback_page": self.open_feedback_page,
            "open_release_page": self.open_release_page,
            "install_update": self.install_update,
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
            self.tray.notify(payload.get("title", APP_NAME), payload.get("message", ""))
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

    def open_portal_browser(self) -> bool:
        self._open_url(BASE_URL)
        return True

    def open_feedback_page(self) -> bool:
        """The empty issue form; only the app and Windows versions are filled in, visibly."""
        query = urlencode({"template": "bug.yml", "surum": f"{__version__}, {windows_name()}"})
        self._open_url(f"{_ISSUES_URL}?{query}")
        return True

    def open_release_page(self) -> bool:
        self._open_url(RELEASES_URL)
        return True

    def install_update(self) -> dict[str, Any]:
        """Only the installed app can replace itself: the portable EXE has no uninstaller next to it."""
        if not (self._app_dir / "unins000.exe").is_file():
            return {"ok": False, "message": "Bu taşınabilir sürüm kendini güncelleyemiyor. İndirme sayfasından kurun."}
        result = self.service.download_update()
        if self._quitting:  # closed while downloading: do not install and reopen behind the user's back
            return {"ok": False, "message": "Uygulama kapanıyor."}
        if not result["ok"]:
            return {"ok": False, "message": result["message"]}
        # /UPDATE: the installer waits for this process to end and starts the app again (packaging/gsb_pulse.iss).
        self._popen(f'"{result["path"]}" /SILENT /NORESTART /UPDATE')
        threading.Timer(1.0, self.quit).start()
        return {"ok": True, "message": "Güncelleme kuruluyor, uygulama birazdan yeniden açılacak."}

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
