"""The only functions page script can call.

pywebview resolves any dotted name from its API object with getattr, so it gets no API object at
all, only functions for `window.expose`, which are looked up by exact name. They are plain closures, not bound methods.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("pulse.host")

_REQUIRED = object()
_TEXT = ((str,), _REQUIRED)
_OPTIONAL_TEXT = ((str, type(None)), None)
_FLAG = ((bool,), _REQUIRED)


def _default(value: Any) -> tuple[tuple[type, ...], Any]:
    return (type(value),), value


# name: ((accepted types, default), ...)
SERVICE_METHODS: dict[str, tuple[tuple[tuple[type, ...], Any], ...]] = {
    "get_state": (),
    "refresh_now": (),
    "get_logs": (),
    "clear_logs": (),
    "connect": (_OPTIONAL_TEXT,),
    "takeover": (),
    "disconnect": (),
    "resolve_kick": (_FLAG, _default(False)),
    "toggle_warp": (),
    "connect_wifi": (_OPTIONAL_TEXT,),
    "scan_wifi": (),
    "scan_modems": (_default(True),),
    "connect_modem": (_TEXT, _TEXT, _default(False)),
    "get_dns_status": (),
    "benchmark_dns": (),
    "apply_dns_preset": (_TEXT,),
    "toggle_custom_dns": (_FLAG,),
    "apply_custom_dns": (_TEXT, _default("")),
    "see_quota_disable_dns": (),
    "flush_dns": (),
    "run_ping_suite": (),
    "run_speed_test": (),
    "set_auto_logout": (((int,), _REQUIRED),),
    "cancel_auto_logout": (),
    "check_updates": (),
    "dismiss_notice": (),
    "get_sanitized_diagnostics": (),
    "add_account": (_TEXT, _TEXT, _TEXT, _default(True)),
    "update_account": (_TEXT, _default(""), _default(""), _default("")),
    "delete_account": (_TEXT,),
    "switch_account": (_TEXT, _default(True)),
    "discover_legacy": (),
    "import_legacy": (),
    "update_settings": (((dict,), _REQUIRED),),
}


def _bridged(name: str, call: Callable[..., Any], params: tuple) -> Callable[..., Any]:
    def function(*args: Any) -> Any:
        values = list(args) + [default for _, default in params[len(args):]]
        if len(values) != len(params) or any(type(v) not in types for v, (types, _) in zip(values, params)):
            logger.warning("Geçersiz arayüz isteği (%s)", name)
            return {"ok": False, "message": "Geçersiz istek."}
        try:
            return call(*values)
        except Exception:
            logger.exception("Arayüz isteği başarısız (%s)", name)
            return {"ok": False, "message": "İşlem tamamlanamadı. Yeniden deneyin. Ne olduğu kayıt dosyasında yazıyor."}

    function.__name__ = name
    return function


def build_bridge(service: Any, host_functions: dict[str, Callable[[], Any]]) -> dict[str, Callable[..., Any]]:
    table = {name: _bridged(name, getattr(service, name), params) for name, params in SERVICE_METHODS.items()}
    for name, call in host_functions.items():
        table[name] = _bridged(name, call, ())
    return table
