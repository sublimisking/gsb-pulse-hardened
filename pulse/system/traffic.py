"""Live throughput and session total of the adapter that carries the connection."""

from __future__ import annotations

import time
from typing import Any, Callable

import psutil

from pulse.system.dns import WindowsDns, pick_traffic

_ADAPTER_REFRESH_SEC = 5.0
_POINTS = 40


def active_adapter_name(wifi_guid: str | None, adapters: Callable[[], list[Any]] | None = None) -> str | None:
    """Windows name of the active Wi-Fi adapter, or of the wired one with the default route."""
    try:
        adapter = pick_traffic((adapters or WindowsDns().adapters)(), wifi_guid)
    except OSError:
        return None
    return adapter.name if adapter else None


def _counters() -> dict[str, tuple[int, int]]:
    return {name: (io.bytes_recv, io.bytes_sent) for name, io in psutil.net_io_counters(pernic=True).items()}


class TrafficMeter:
    """`adapter` returns the name of the adapter to measure; `counters` returns {name: (received, sent)}."""

    def __init__(
        self,
        adapter: Callable[[], str | None],
        counters: Callable[[], dict[str, tuple[int, int]]] = _counters,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._find_adapter = adapter
        self._read = counters
        self._clock = clock
        self._last_ts = self._checked_at = clock()
        self._last = counters()
        self._name = adapter()
        self._session = [0, 0]
        self._history: tuple[list[float], list[float]] = ([], [])

    def reset_session(self) -> None:
        """Only for a new portal session, not for a status refresh."""
        self._session = [0, 0]

    def sample(self) -> dict[str, Any]:
        now = self._clock()
        if now - self._checked_at >= _ADAPTER_REFRESH_SEC:
            self._name, self._checked_at = self._find_adapter(), now
        current = self._read()
        after = current.get(self._name or "", (0, 0))
        before = self._last.get(self._name or "", after)
        elapsed = max(now - self._last_ts, 0.25)
        self._last, self._last_ts = current, now

        rates = []
        for i in (0, 1):
            moved = max(0, after[i] - before[i])
            self._session[i] += moved
            rates.append(round(moved / elapsed / 1024.0, 1))
            self._history[i].append(rates[i])
            del self._history[i][:-_POINTS]
        rx_mb, tx_mb = (total / (1024.0 * 1024.0) for total in self._session)
        return {
            "rx_kbps": rates[0],
            "tx_kbps": rates[1],
            "session_rx_mb": round(rx_mb, 2),
            "session_tx_mb": round(tx_mb, 2),
            "session_total_mb": round(rx_mb + tx_mb, 2),
            "spark_rx": list(self._history[0]),
            "spark_tx": list(self._history[1]),
        }
