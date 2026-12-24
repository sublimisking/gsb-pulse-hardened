"""Manual update check: one HTTPS request, nothing is downloaded."""

from __future__ import annotations

from collections.abc import Callable
import json
import re
from typing import Any

import requests

from pulse.system.probes import USER_AGENT, new_session
from pulse.version import REPOSITORY, __version__

API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases/latest"  # what the browser opens; never taken from an answer
MAX_BYTES = 512 * 1024
_TAG = re.compile(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", re.ASCII)

Version = tuple[int, ...]


def parse_version(text: Any) -> Version | None:
    match = _TAG.fullmatch(text) if isinstance(text, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def _latest(body: bytes) -> Version | None:
    try:
        release = json.loads(body)
    except (ValueError, RecursionError):
        return None
    if not isinstance(release, dict) or release.get("draft") is not False or release.get("prerelease") is not False:
        return None
    return parse_version(release.get("tag_name"))


def check(make_session: Callable[[], Any] = new_session, current: str = __version__) -> dict[str, Any]:
    def answer(ok: bool, message: str, latest: str = "") -> dict[str, Any]:
        return {
            "ok": ok, "has_update": bool(latest), "latest_version": latest, "current_version": current, "message": message,
        }

    failed = answer(False, "Güncellemeye bakılamadı. İnternet bağlantınızı kontrol edip biraz sonra yeniden deneyin.")
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    try:
        with make_session() as session, session.get(
            API_URL, headers=headers, timeout=8.0, allow_redirects=False, stream=True
        ) as response:
            if response.status_code == 404:
                return answer(True, f"Henüz yayımlanmış bir sürüm yok. Sizdeki sürüm: {current}.")
            if response.status_code != 200:
                return failed
            body = b""
            for chunk in response.iter_content(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    return failed
    except requests.RequestException:
        return failed
    latest = _latest(body)
    if latest is None:
        return failed
    if latest <= parse_version(current):
        return answer(True, f"Yeni sürüm yok. Sizdeki sürüm güncel: {current}.")
    text = ".".join(map(str, latest))
    return answer(True, f"Yeni sürüm var: {text}. Sizdeki sürüm: {current}. İndirme sayfasından kurabilirsiniz.", text)
