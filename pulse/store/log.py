"""Redacted rotating log file plus the in-memory ring shown in the UI."""

from __future__ import annotations

import html
import ipaddress
import logging
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import quote, quote_plus

FIXED_DNS = frozenset({
    "1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "9.9.9.9", "149.112.112.112",
    "94.140.14.14", "94.140.15.15", "208.67.222.222", "208.67.220.220",
})
HIDDEN = "<gizli>"

_PATTERNS = [
    (re.compile(p, re.I | re.S), r)
    for p, r in (
        (r"((?:set-)?cookie['\"]?\s*[:=]\s*)[^\r\n]+", rf"\1{HIDDEN}"),
        (r"(jsessionid['\"]?\s*[:=,]\s*(?:value=)?['\"]?)[^;'\"\s,&}<>]+", rf"\1{HIDDEN}"),
        (r"(viewstate[^<>\n]*?value=['\"])[^'\"]*", rf"\1{HIDDEN}"),
        (r"(value=['\"])[^'\"]*(?=['\"][^<>\n]*viewstate)", rf"\1{HIDDEN}"),
        (r"(viewstate[^<>]*>\s*<!\[CDATA\[).*?(?=\]\])", rf"\1{HIDDEN}"),
        (r"(viewstate(?::\d+)?(?:%3A\d+)?['\"]?\s*[:=]\s*['\"]?)(?!<gizli>)[^'\"\s,&}<>]+", rf"\1{HIDDEN}"),
        (r"((?:j_password|j_username|password|sifre|şifre)['\"]?\s*[:=]\s*['\"]?)[^'\"\s,&}]+", rf"\1{HIDDEN}"),
        (r"([A-Z]:[\\/]+Users[\\/]+)(?:[^\\/'\"\r\n:*?<>|]|'(?=\w))+", r"\1<kullanici>"),  # O'Brien is one name
        (r"(?<![0-9a-f])(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}(?![0-9a-f])", "<mac>"),
        (r"(?<!\d)\d{11}(?!\d)", "<tc>"),
    )
]
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)")
_IPV6 = re.compile(r"(?<![\w:.])(?=[0-9A-Fa-f]*:[0-9A-Fa-f]*:)[0-9A-Fa-f:]+(?:(?:\.\d{1,3}){3})?(?:%\w+)?(?![\w:])")


def _hide_ip(match: re.Match) -> str:
    text = match.group(0)
    try:
        ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return text
    return text if text in FIXED_DNS else "<ip>"


class Redactor:
    """Removes known secrets (password, owner name, label, TC) and sensitive patterns."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._secrets: set[str] = set()
        self._compiled: re.Pattern | None = None

    def add(self, *values: str | None) -> None:
        with self._lock:
            for value in values:
                if not value or len(value.strip()) < 3:
                    continue
                forms = {value, value.strip(), repr(value)[1:-1], quote(value, safe=""),
                         quote_plus(value), html.escape(value)}
                if not forms <= self._secrets:
                    self._secrets |= forms
                    self._compiled = None

    def __call__(self, text: str) -> str:
        with self._lock:
            if self._compiled is None and self._secrets:
                ordered = sorted(self._secrets, key=len, reverse=True)
                self._compiled = re.compile("|".join(map(re.escape, ordered)), re.I)
            known = self._compiled
        if known:
            text = known.sub(HIDDEN, text)
        for pattern, replacement in _PATTERNS:
            text = pattern.sub(replacement, text)
        return _IPV6.sub(_hide_ip, _IPV4.sub(_hide_ip, text))


_LEVELS = {"info": logging.INFO, "success": logging.INFO, "warn": logging.WARNING, "error": logging.ERROR}
_NAMES = {logging.DEBUG: "info", logging.INFO: "info", logging.WARNING: "warn"}


class _Handler(RotatingFileHandler):
    def __init__(self, app_log: "AppLog", path: Path, max_bytes: int, files: int) -> None:
        super().__init__(path, maxBytes=max_bytes, backupCount=files - 1, encoding="utf-8", delay=True)
        self._app_log = app_log
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))

    def format(self, record: logging.LogRecord) -> str:
        record.exc_text = None
        text = self._app_log.redactor(super().format(record))
        record.exc_text = None
        return text

    def emit(self, record: logging.LogRecord) -> None:
        super().emit(record)
        if not getattr(record, "file_only", False):
            self._app_log._remember(record)

    def handleError(self, record: logging.LogRecord) -> None:
        pass  # the default prints the unredacted record to stderr


class AppLog:
    """Everything logged under the `pulse` logger ends up here, redacted."""

    def __init__(
        self,
        log_dir: Path,
        redactor: Redactor | None = None,
        on_entry: Callable[[dict[str, str]], None] | None = None,
        *,
        max_bytes: int = 512 * 1024,
        files: int = 3,
        ring: int = 300,
    ) -> None:
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        self.path = log_dir / "pulse.log"
        self.redactor = redactor or Redactor()
        self.on_entry = on_entry
        self._ring: deque[dict[str, str]] = deque(maxlen=ring)
        self._ring_lock = threading.Lock()
        self._restore: tuple | None = None
        self._logger = logging.getLogger("pulse")
        self._logger.setLevel(logging.INFO)
        self._logger.propagate = False
        self._handler = _Handler(self, self.path, max_bytes, files)
        self._logger.addHandler(self._handler)

    def add(self, level: str, message: str) -> None:
        self._logger.log(_LEVELS.get(level, logging.INFO), "%s", message, extra={"ui_level": level})

    def entries(self) -> list[dict[str, str]]:
        with self._ring_lock:
            return list(self._ring)

    def clear(self) -> None:
        with self._ring_lock:
            self._ring.clear()

    def _remember(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if record.exc_info and record.exc_info[0]:
            message += f" ({record.exc_info[0].__name__}: {record.exc_info[1]})"
        entry = {
            "ts": time.strftime("%H:%M:%S", time.localtime(record.created)),
            "level": getattr(record, "ui_level", _NAMES.get(record.levelno, "error")),
            "message": self.redactor(message),
        }
        with self._ring_lock:
            self._ring.append(entry)
        if self.on_entry:
            try:
                self.on_entry(entry)
            except Exception:
                pass

    def install_exception_hooks(self) -> None:
        """Uncaught exceptions of every thread; tracebacks carry no local values."""
        if self._restore:
            return
        self._restore = (sys.excepthook, threading.excepthook)

        def main_hook(kind, value, trace):
            self._logger.critical("Beklenmeyen hata", exc_info=(kind, value, trace))

        def thread_hook(args):
            name = args.thread.name if args.thread else "?"
            self._logger.critical(
                "İş parçacığı hatası: %s", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback)
            )

        sys.excepthook, threading.excepthook = main_hook, thread_hook

    def close(self) -> None:
        if self._restore:
            sys.excepthook, threading.excepthook = self._restore
            self._restore = None
        self._logger.removeHandler(self._handler)
        self._handler.close()
