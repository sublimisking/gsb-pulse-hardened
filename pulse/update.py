"""Update check and download, both only on a click.

An installer is run only if it carries a signature of this version made with the release key, which is not on GitHub.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
from pathlib import Path
import re
from typing import Any

import requests

from pulse.system.probes import USER_AGENT, new_session
from pulse.version import REPOSITORY, __version__

API_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES_URL = f"https://github.com/{REPOSITORY}/releases/latest"  # what the browser opens; never taken from an answer
DOWNLOAD_URL = f"https://github.com/{REPOSITORY}/releases/download/v{{version}}/{{name}}"
INSTALLER = "GSB-Pulse-Hardened-Setup.exe"
MAX_BYTES = 512 * 1024
MAX_INSTALLER_BYTES = 150 * 1024 * 1024
# RSA 3072 public key of the release signature, exponent 65537. The private half stays on the author's PC.
PUBLIC_KEY = int(
    "c5fcdf712f7bcf26878c22f22ceaad429aa931a8942182352a7a1cac47df9a15c03bf0581c1e302669b206da5d472af0"
    "b3587f86c528f72ba449031df2cc98d820b4179e7c8d51f4e0febc174622bf88e231f59f022e1633c440b1387545acca"
    "676977a33797d8166fdfb58e961102406592a8ae5b7b38bdf3116ee1e50fdc6bdbfa54ad15e85344ea4e75eb7075d6e8"
    "b40794e44a6773ded01ed62d34354c41035a780d5f9b43c053b1f6f8b87134430a225f2e9502f4dccf0776b1923cac42"
    "94e3aaf398baaee1d811617211308c301c67a83f33c12e3915dc4e2dfd527f5e3a5095a30adb3559333058e2bc81553e"
    "c18582940c35b96cdcec455c40f21e3dc1bf39af99d1095780cd0bd7353bffbc4810f8d6dff3934a7062bff6bd5db1f3"
    "41626624aa2b2298ca74f73e1c3c1d326d92566b37690ec4af2db027262ef4bca2e0190cf2b2f6c38cde373e2573019b"
    "4a17effb45280028c292d16c59213e8e869f3cb2ae9e22ab69da46c6cf0b85e4a7de712bf17cd0bb30a9a55bf4bb37f3",
    16,
)
_SHA256_INFO = bytes.fromhex("3031300d060960864801650304020105000420")  # PKCS#1 v1.5 DigestInfo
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


def signed_message(version: str, installer_sha256: str) -> bytes:
    """What the release signs. The version is part of it, so an old installer cannot pose as a new one."""
    return f"GSB Pulse Hardened {version}\n{installer_sha256}\n".encode("ascii")


def verify(message: bytes, signature: bytes, key: int | None = None) -> bool:
    key = key or PUBLIC_KEY
    size = (key.bit_length() + 7) // 8
    if len(signature) != size or int.from_bytes(signature, "big") >= key:
        return False
    tail = _SHA256_INFO + hashlib.sha256(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(tail) - 3) + b"\x00" + tail
    return pow(int.from_bytes(signature, "big"), 65537, key).to_bytes(size, "big") == expected


def _fetch(session: Any, url: str, limit: int) -> bytes | None:
    """None for anything but a complete answer within `limit`. GitHub redirects downloads to its file host."""
    with session.get(url, headers={"User-Agent": USER_AGENT}, timeout=20.0, stream=True) as response:
        if response.status_code != 200 or not str(response.url).startswith("https://"):
            return None
        body = bytearray()
        for chunk in response.iter_content(65536):
            body += chunk
            if len(body) > limit:
                return None
    return bytes(body)


def download(folder: Path, make_session: Callable[[], Any] = new_session, current: str = __version__) -> dict[str, Any]:
    """Fetch the latest installer into `folder`; `path` is set only when its signature holds."""
    def answer(message: str, path: Path | None = None) -> dict[str, Any]:
        return {"ok": path is not None, "message": message, "path": str(path or "")}

    found = check(make_session, current)
    if not found["has_update"]:
        return answer(found["message"])
    version = found["latest_version"]
    failed = answer("Güncelleme indirilemedi. İnternet bağlantınızı kontrol edip yeniden deneyin.")
    target = Path(folder) / INSTALLER
    try:
        with make_session() as session:
            signature = _fetch(session, DOWNLOAD_URL.format(version=version, name=f"{INSTALLER}.sig"), 1024)
            body = signature and _fetch(session, DOWNLOAD_URL.format(version=version, name=INSTALLER), MAX_INSTALLER_BYTES)
        if not body:
            return failed
        if not verify(signed_message(version, hashlib.sha256(body).hexdigest()), signature):
            return answer("İndirilen dosyanın imzası doğrulanamadı, kurulmadı.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    except (requests.RequestException, OSError):
        return failed
    return answer(f"{version} indirildi.", target)
