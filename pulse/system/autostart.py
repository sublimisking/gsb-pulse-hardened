"""Start with Windows: the per-user Run value `GSBPulseHardened`, always minimized."""

from __future__ import annotations

import sys
import winreg
from typing import Any

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "GSBPulseHardened"


class Autostart:
    def __init__(
        self, exe: str = sys.executable, installed: bool = bool(getattr(sys, "frozen", False)), registry: Any = winreg
    ) -> None:
        self._command = f'"{exe}" --minimized'
        self._installed = installed
        self._registry = registry

    def is_enabled(self) -> bool:
        reg = self._registry
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_QUERY_VALUE) as key:
                reg.QueryValueEx(key, VALUE_NAME)
                return True
        except OSError:
            return False

    def repair(self) -> None:
        """Rewrite an existing value that differs from ours, e.g. after the app was moved."""
        if not self._installed:
            return
        reg = self._registry
        try:
            with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_QUERY_VALUE) as key:
                value = reg.QueryValueEx(key, VALUE_NAME)[0]
        except OSError:
            return  # off
        if value != self._command:
            self.set_enabled(True)

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        if enabled and not self._installed:
            return {"ok": False, "message": "Bilgisayar açılınca başlatma yalnızca kurulu uygulamada açılabilir."}
        reg = self._registry
        try:
            with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE) as key:
                if enabled:
                    reg.SetValueEx(key, VALUE_NAME, 0, reg.REG_SZ, self._command)
                else:
                    try:
                        reg.DeleteValue(key, VALUE_NAME)
                    except FileNotFoundError:
                        pass
        except OSError as exc:
            return {"ok": False, "message": f"Windows başlangıç ayarı yazılamadı (kod={exc.winerror or exc.errno})."}
        return {"ok": True, "message": "Bilgisayar açılınca başlatma açıldı." if enabled else "Bilgisayar açılınca başlatma kapatıldı."}
