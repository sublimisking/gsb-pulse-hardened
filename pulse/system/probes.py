"""Internet state, ping suite and speed test. Proxy and CA settings from the environment are ignored."""

from __future__ import annotations

import socket
import threading
import time
from typing import Any, Callable

import requests

from pulse.version import __version__

USER_AGENT = f"GSBPulseHardened/{__version__}"
CONNECTIVITY_PROBES = [
    ("http://clients3.google.com/generate_204", 204),
    ("http://connectivitycheck.gstatic.com/generate_204", 204),
    ("http://www.msftconnecttest.com/connecttest.txt", 200),
]
PING_TARGETS = [
    ("GSB giriş sayfası", "wifi.gsb.gov.tr", 443),
    ("Cloudflare", "1.1.1.1", 443),
    ("Google DNS", "8.8.8.8", 443),
    ("Steam CDN", "store.steampowered.com", 443),
]

SPEED_URL = "https://speed.cloudflare.com"
DOWNLOAD_CAP = 8_000_000
UPLOAD_CAP = 2 * 1024 * 1024
SPEED_TEST_MAX_MB = 10  # download cap + upload cap, for the UI text


def new_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    return session


def _run_parallel(tasks: list[Callable[[], Any]], total: float, enough: Callable[[list[Any]], bool]) -> list[Any]:
    """Results in task order, None for failed or late ones. Daemon threads, so a stuck lookup blocks nobody."""
    results: list[Any] = [None] * len(tasks)
    finished = [False] * len(tasks)
    changed = threading.Condition()

    def work(i: int) -> None:
        value = None
        try:
            value = tasks[i]()
        except (OSError, requests.RequestException):
            pass
        finally:
            with changed:
                results[i], finished[i] = value, True
                changed.notify()

    for i in range(len(tasks)):
        threading.Thread(target=work, args=(i,), daemon=True).start()

    def ready() -> bool:
        done = finished.index(False) if False in finished else len(tasks)
        return done == len(tasks) or enough(results[:done])

    with changed:
        changed.wait_for(ready, timeout=total)
        return list(results)


def _probe(url: str, expected: int, timeout: float, make_session: Callable[[], Any]) -> dict[str, Any] | None:
    session = make_session()
    try:
        start = time.perf_counter()
        with session.get(url, timeout=timeout, allow_redirects=False, stream=True) as response:
            latency = int((time.perf_counter() - start) * 1000)
            code = response.status_code
            online, redirect = code == expected, None
            if online and expected == 200:
                body = next(response.iter_content(4096), b"")
                if b"Microsoft Connect Test" not in body:
                    online, redirect = False, url
            elif not online:
                if not (300 <= code < 400 or code == 200):
                    return None
                redirect = response.headers.get("Location") or None
        return {"online": online, "captive_portal": not online, "latency_ms": latency, "redirect_url": redirect}
    finally:
        session.close()


def check_internet(
    timeout: float = 3.0, total: float = 4.0, make_session: Callable[[], Any] = new_session
) -> dict[str, Any]:
    """Online, captive or offline. All probes start together; the first usable answer in list order decides."""
    answers = _run_parallel(
        [lambda u=u, c=c: _probe(u, c, timeout, make_session) for u, c in CONNECTIVITY_PROBES],
        total,
        enough=any,
    )
    offline = {"online": False, "captive_portal": False, "latency_ms": None, "redirect_url": None}
    return next((a for a in answers if a), offline)


def ping_suite(
    timeout: float = 2.2, total: float = 5.0, connect: Callable[..., Any] = socket.create_connection
) -> dict[str, Any]:
    def ping(host: str, port: int) -> int:
        start = time.perf_counter()
        with connect((host, port), timeout=timeout):
            return max(1, round((time.perf_counter() - start) * 1000))

    times = _run_parallel(
        [lambda h=h, p=p: ping(h, p) for _, h, p in PING_TARGETS], total, enough=lambda _: False
    )
    return {
        "results": [
            {"name": name, "host": host, "ok": ms is not None, "ms": ms}
            for (name, host, _), ms in zip(PING_TARGETS, times)
        ],
        "ts": int(time.time()),
    }


def speed_test(
    max_download_sec: float = 3.8,
    make_session: Callable[[], Any] = new_session,
    clock: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    ping_ms: int | None = None
    down = up = 0.0
    used = 0

    def used_mb() -> float:
        return round(used / (1024.0 * 1024.0), 2)

    session = make_session()
    session.headers.update({"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    try:
        first = session.get(f"{SPEED_URL}/__down?bytes=0", timeout=5.0)
        if first.status_code >= 400:
            return {"ok": False, "message": f"Hız ölçümü sunucusu yanıt vermedi (HTTP {first.status_code})."}
        start = clock()  # second request on the open connection: round trip without the TLS handshake
        session.get(f"{SPEED_URL}/__down?bytes=0", timeout=4.0)
        ping_ms = max(1, round((clock() - start) * 1000))

        received = 0
        start = clock()
        with session.get(f"{SPEED_URL}/__down?bytes={DOWNLOAD_CAP}", stream=True, timeout=6.0) as response:
            response.raise_for_status()
            for chunk in response.iter_content(chunk_size=32768):
                received += len(chunk)
                used += len(chunk)
                if received >= DOWNLOAD_CAP or clock() - start >= max_download_sec:
                    break
        down = round(received * 8.0 / (max(0.05, clock() - start) * 1_000_000.0), 2)

        size = 256 * 1024 if down < 2.0 else 768 * 1024 if down < 8.0 else UPLOAD_CAP
        used += size  # counted before sending: a failed upload may have used all of it
        start = clock()
        session.post(f"{SPEED_URL}/__up", data=b"0" * size, timeout=8.0).raise_for_status()
        up = round(size * 8.0 / (max(0.05, clock() - start) * 1_000_000.0), 2)
        ok = True
        message = f"Hız ölçümü bitti: indirme {down} Mbps, yükleme {up} Mbps, tepki süresi {ping_ms} ms, {used_mb()} MB kullanıldı"
    except requests.RequestException as exc:
        ok = False
        message = (
            "Hız ölçülemedi: internet bağlantısı yok veya sunucuya ulaşılamıyor "
            f"({type(exc).__name__}). {used_mb()} MB kullanıldı."
        )
    finally:
        session.close()
    return {
        "ok": ok, "ping_ms": ping_ms, "download_mbps": down, "upload_mbps": up,
        "used_mb": used_mb(), "message": message,
    }
