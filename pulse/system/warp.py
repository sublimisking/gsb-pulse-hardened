"""Cloudflare WARP through the `warp-cli` in its install directory."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from pulse.system import paths

_LABELS = {
    "not_installed": "Kurulu Değil",
    "connected": "WARP Aktif",
    "connecting": "WARP Bağlanıyor…",
    "disconnected": "WARP Kapalı",
    "unknown": "WARP Durumu Okunamadı",
}


def run_hidden(args: list[str], timeout: float) -> tuple[int, str]:
    done = subprocess.run(
        args, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return done.returncode, (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace").strip()


def parse_status(output: str) -> str:
    """State from the `Status update: X` line only; reason and network lines may name other states."""
    match = re.search(r"^\s*status(?:\s+update)?\s*:\s*([a-z]+)", output, re.IGNORECASE | re.MULTILINE)
    word = match.group(1).lower() if match else ""
    return word if word in ("connected", "connecting", "disconnected") else "unknown"


class Warp:
    def __init__(
        self,
        find: Callable[[], Path | None] = paths.warp_cli,
        run: Callable[[list[str], float], tuple[int, str]] = run_hidden,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._find = find
        self._run = run
        self._clock = clock
        self._sleep = sleep

    def _call(self, exe: Path, command: str, timeout: float) -> tuple[int, str]:
        try:
            return self._run([str(exe), command], timeout)
        except subprocess.TimeoutExpired:
            return -1, "warp-cli zamanında yanıt vermedi"
        except OSError:
            return -1, "warp-cli çalıştırılamadı"

    def status(self) -> dict[str, Any]:
        exe = self._find()
        state = parse_status(self._call(exe, "status", 5)[1]) if exe else "not_installed"
        return {
            "installed": exe is not None,
            "state": state,
            "connected": state == "connected",
            "label": _LABELS[state],
        }

    def connect(self, wait: float = 6.0) -> dict[str, Any]:
        return self._switch("connect", "connected", wait, "WARP başlatılamadı",
                            "Cloudflare WARP bağlantısı aktif.", "WARP bağlantı komutu gönderildi.")

    def disconnect(self, wait: float = 4.0) -> dict[str, Any]:
        return self._switch("disconnect", "disconnected", wait, "WARP kapatılamadı",
                            "Cloudflare WARP kapatıldı.", "WARP kapatma komutu gönderildi.")

    def _switch(self, command: str, goal: str, wait: float, failed: str, done: str, sent: str) -> dict[str, Any]:
        exe = self._find()
        if not exe:
            return {"ok": False, "message": "Cloudflare WARP kurulu değil."}
        code, output = self._call(exe, command, 8)
        if code != 0:
            return {"ok": False, "message": f"{failed}: {output or f'kod={code}'}"}
        deadline = self._clock() + wait
        while self._clock() < deadline:
            if self.status()["state"] == goal:
                return {"ok": True, "message": done}
            self._sleep(0.5)
        return {"ok": True, "message": sent}
