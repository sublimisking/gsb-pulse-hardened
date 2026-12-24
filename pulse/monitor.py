"""What the app knows: facts, checks that are dropped when stale, account binding and the snapshot."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import logging
import threading
import time
from typing import Any

from pulse import snapshot
from pulse.intent import SURVEY_REASON, Event, Intent, State, pause_reason, transition
from pulse.portal.client import MSG_SURVEY, TICKET_SECONDS, KickTicket
from pulse.portal.parsing import PortalStatus, fold
from pulse.snapshot import Facts
from pulse.store.log import AppLog
from pulse.store.vault import Vault
from pulse.system.wifi import LOCATION_DENIED
from pulse.version import APP_NAME
from pulse.worker import Worker

HEARTBEAT_LIMIT = 180.0
CHECK_LIMIT = 90.0  # a check takes 30 s at worst
CACHE_SECONDS = 240
SURVEY_CHECK_SECONDS = 60.0  # between status reads while the portal wants a survey
SURVEY_TITLE = "Yurt sizden bir anket istiyor"
OTHER_APP = (
    "Diğer GSB Pulse uygulaması da açık. İkisi aynı oturum için yarışmasın diye otomatik bağlanma bekliyor. "
    "Bu uygulamayı kullanmak için diğerinden çıkın."
)

_logger = logging.getLogger("pulse")


@dataclass(frozen=True)
class PendingKick:
    account_id: str
    ticket: KickTicket
    source: str


class Monitor(Worker):
    """State, events and read-only checks. Operations are in `Engine`."""

    def __init__(
        self, *, vault: Vault, log: AppLog, emit: Callable[[str, Any], None],
        make_portal: Callable[[bool, Callable[[float], None]], Any], wifi: Any, dns: Any, warp: Any,
        probes: Any, traffic: Any, resolve: Callable[[], str], clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] | None = None,
        spawn: Callable[[Callable[[], None]], None] | None = None, other_app: Callable[[], bool] = lambda: False,
    ) -> None:
        super().__init__(monotonic)
        self.vault, self.log, self.wifi, self.dns = vault, log, wifi, dns
        self.warp, self.probes, self.traffic, self._resolve_portal = warp, probes, traffic, resolve
        self._emit_event, self._clock, self._make_portal = emit, clock, make_portal
        self._sleep, self._other_app = sleep or self.nap, other_app
        self._spawn = spawn or (lambda work: threading.Thread(target=work, daemon=True, name="pulse-check").start())
        self.rebuild_portal()

        self._publish_lock = threading.RLock()
        self._sequence = self._applied = 0
        self.facts = Facts()
        self._bandwidth = traffic.sample()
        self.visible = True
        self.legacy_configs: list[dict[str, str]] = []
        self.notice = ""  # shown until the user closes it
        self.other_app_running = False

        now = monotonic()
        self._intent = Intent()
        self._kick: PendingKick | None = None
        self._session_account: str | None = None  # whose password opened the current portal session
        self._open_owner: str | None = None  # name on the last open session seen, until it is known to be closed
        self._maybe_open = False  # the last session seen here was not seen closed; survives a Wi-Fi gap
        self._open_while_offline = False  # it was seen open although the internet did not work
        self._portal_misses = 0  # status reads in a row without a usable page, while not online
        self._posts = self._failed_runs = 0  # unattended password POSTs and posting runs since the last success
        self._survey_posts = 0  # the POSTs a survey answered; they are not in `_posts`
        self._survey_known = False  # the user has been told; until a session is seen open
        self._survey_seen_at = float("-inf")
        self._portal_at = float("-inf")
        self._next_check = now
        self._checking = self._fresh = False
        self._check_started = now
        self._wifi_seen: tuple[bool, str] | None = None
        self._wifi_misses = 0
        self._left_wifi = False
        self._low_quota_notified = False
        self._logout_at: float | None = None

        self._checked_at = now
        self._check_limit = HEARTBEAT_LIMIT
        self._was_alive = False
        self._traffic_failed = False

    def rebuild_portal(self) -> None:
        self.portal = self._make_portal(self.vault.settings()["tls_chain_fallback"], self._sleep)

    # -- the ticker's work

    def pulse(self) -> None:
        """Once a second: traffic, and a watch over the worker."""
        try:
            sample = self.traffic.sample()
            with self._lock:
                self._bandwidth = sample
            if self.visible:
                self.emit("bandwidth", sample)
            self._traffic_failed = False
        except Exception:
            if not self._traffic_failed:
                _logger.exception("Trafik ölçülemedi")
            self._traffic_failed = True
        super().pulse()
        self.watch_other_app()
        alive = self.alive()
        if alive != self._was_alive:
            self._was_alive = alive
            self.publish()

    def watch_other_app(self) -> bool:
        """Whether the original app runs now; tells the user when that changes."""
        running = self._other_app()
        with self._lock:
            changed, self.other_app_running = running != self.other_app_running, running
        if changed and running:
            self.log.add("warn", OTHER_APP)
            self.notify("warn", APP_NAME, OTHER_APP)
        elif changed:
            self.log.add("info", "Diğer GSB Pulse uygulaması kapandı, otomatik bağlanma devam edebilir.")
            self._next_check = float("-inf")
            self.wake()
        if changed:
            self.publish()
        return running

    def _heartbeat(self) -> float:
        """The older of: last worker round without an error, last completed check."""
        return min(self._beat, self._checked_at)

    def alive(self) -> bool:
        now = self._mono()
        stuck = self._checking and now - self._check_started > CHECK_LIMIT
        return self.running() and not stuck and now - self._heartbeat() < self._check_limit

    # -- state

    def emit(self, event: str, payload: Any) -> None:
        if self._stopping.is_set():
            return
        try:
            self._emit_event(event, payload)
        except Exception as error:
            if event != "log":
                _logger.warning("Arayüz olayı iletilemedi: %s (%s)", event, type(error).__name__)

    def publish(self) -> None:
        try:
            with self._publish_lock:
                self.emit("state", self.snapshot())
        except Exception:
            _logger.exception("Durum yayınlanamadı")

    def notify(self, level: str, title: str, message: str) -> None:
        self.emit("notify", {"level": level, "title": title, "message": message})

    def _interval(self) -> float:
        return max(10, self.vault.settings()["check_interval_sec"])

    def update(self, **facts: Any) -> None:
        with self._lock:
            self.facts = replace(self.facts, **facts)

    def _move(self, event: Event, *, reason: str = "", message: str = "") -> None:
        with self._lock:
            self._intent = transition(self._intent, event, self._mono(), reason=reason, message=message)

    @staticmethod
    def _kick_info(kick: PendingKick) -> dict[str, Any]:
        return {
            "device_summary": kick.ticket.device_summary, "source": kick.source, "created_at": kick.ticket.created_at,
        }

    def _open_kick(self) -> PendingKick | None:
        """The prompt the user can still answer; an older one only leads to starting over."""
        kick = self._kick
        return kick if kick and self._clock() - kick.ticket.created_at <= TICKET_SECONDS else None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            facts, intent, kick = self.facts, self._intent, self._open_kick()
            busy = bool(self._op and self._op.message)
            busy_message, bandwidth, logout_at = self._busy_message, self._bandwidth, self._logout_at
            session_account = self._session_account
        settings = self.vault.settings()
        active = self.vault.active_account_id()
        account = session_account or active
        paused = settings["auto_pilot"]
        if pause_reason(intent) == SURVEY_REASON:  # also without Auto-Pilot; while online only if the page is seen
            paused = facts.portal.survey or not facts.internet["online"]
        paused = paused and not facts.portal.authenticated
        beat_age = self._mono() - self._heartbeat()
        pause_message = intent.message if paused and not intent.allows(self._mono()) else ""
        reason = pause_reason(intent) if pause_message else ""
        if paused and self.other_app_running and not reason:
            pause_message, reason = OTHER_APP, "other_app"
        return snapshot.build(
            facts, now=self._clock(), busy=busy, busy_message=busy_message if busy else "", settings=settings,
            accounts=self.vault.accounts(), active_account_id=active,
            history=self.vault.quota_history(account, limit=30) if account else [],
            today=self.vault.todays_quota_history(account) if account else [],
            bandwidth=bandwidth, pending_kick=self._kick_info(kick) if kick else None,
            pause_message=pause_message,
            notice=self.notice, other_app_running=self.other_app_running, legacy_configs=self.legacy_configs, auto_logout_at=logout_at,
            autopilot={
                "intent": State.ACTIVE.value if intent.allows(self._mono()) else intent.state.value,
                "reason": reason,
                "alive": self.alive(), "heartbeat_at": self._clock() - beat_age,
            },
        )

    # -- looking at the network

    def read_dns(self) -> dict[str, Any]:
        dns = {**self.dns.status(), "system_gsb_ip": self._resolve_portal()}
        self.update(dns=dns)
        return dns

    def _read_portal(self) -> PortalStatus:
        status = self.portal.status()
        self.log.redactor.add(status.owner_name)
        return status

    def look(self, portal: bool | None = None) -> bool:
        """Read everything and store it, unless an operation began or ended meanwhile.

        `portal`: True reads the portal page, False keeps what is known, None reads it when due.
        """
        with self._lock:
            self._sequence += 1
            generation, sequence, seen = self._generation, self._sequence, self._wifi_seen

        def stale() -> bool:
            return generation != self._generation

        wifi = self.wifi.status()
        internet = self.probes.check_internet()
        if stale():
            return False
        warp = self.warp.status()
        dns = {**self.dns.status(), "system_gsb_ip": self._resolve_portal()}
        if portal is None:
            poll = self.vault.settings()["quota_poll_sec"]
            survey = pause_reason(self._intent) == SURVEY_REASON
            now_online = internet["online"] and not self.facts.internet["online"]
            portal = (
                (now_online if survey else not internet["online"])
                or self._mono() - self._portal_at >= (SURVEY_CHECK_SECONDS if survey else poll)
                or self._wifi_key(wifi, seen) != seen
            )
        if stale():
            return False
        status = self._read_portal() if portal else None
        interval, new_survey = self._interval(), False
        with self._lock:
            if stale() or sequence < self._applied:
                return False
            self._applied = sequence
            now = self._mono()
            self.update(wifi=wifi, internet=internet, warp=warp, dns=dns)
            if status:
                self.update(portal=status)
                self._portal_at = now
                new_survey = self._watch_survey(status)
            if internet["online"]:
                self._open_while_offline, self._portal_misses = False, 0
            self._watch_wifi(wifi, internet)
            self._checked_at, self._next_check, self._fresh = now, now + interval, True
            self._check_limit = HEARTBEAT_LIMIT + interval
        if status:
            self._remember(status)
        if new_survey:
            self._tell_survey()
        return True

    def _watch_survey(self, status: PortalStatus) -> bool:
        """Follow the survey on the status page. True if the user has to be told about it."""
        with self._lock:
            if status.survey:
                self._survey_seen_at = self._mono()
                self._move(Event.SURVEY, message=MSG_SURVEY)
                if self._intent.state is not State.SURVEY or self._survey_known:
                    return False
                self._survey_known = True
                return True
            if status.authenticated:
                self._survey_known = False
            if status.authenticated or status.login_page:
                self._move(Event.SURVEY_DONE, reason="open" if status.authenticated else "")
            return False

    def _tell_survey(self) -> None:
        self.log.add("warn", MSG_SURVEY)
        self.notify("warn", SURVEY_TITLE, MSG_SURVEY)

    @staticmethod
    def _wifi_key(wifi: dict[str, Any], before: tuple[bool, str] | None) -> tuple[bool, str] | None:
        """(connected, last known name). An unreadable adapter is not a disconnected one."""
        if not wifi["connected"] and wifi["state"] == LOCATION_DENIED:
            return before
        return wifi["connected"], wifi["ssid"] or (before[1] if before else "")

    def _watch_wifi(self, wifi: dict[str, Any], internet: dict[str, Any]) -> None:
        """One failed reading is not a disconnect: it takes two, or no network answer at all."""
        before, now = self._wifi_seen, self._wifi_key(wifi, self._wifi_seen)
        if now is None or now is before:
            return
        if now[0]:
            self._wifi_misses, self._left_wifi = 0, False
            renamed = bool(before and before[1] and now[1] != before[1])
            if renamed:
                self._open_owner, self._maybe_open = None, False
            if before and (renamed or not before[0]):
                self._move(Event.WIFI_REJOINED)
        else:
            self._wifi_misses += 1
            if self._wifi_misses < 2 and (internet["online"] or internet["captive_portal"]):
                return
            if before and before[0]:
                self._left_wifi, self._open_owner = True, None
        self._wifi_seen = now

    def _session_owner(self, status: PortalStatus) -> str | None:
        """The account this portal session is known to belong to."""
        owner, mine, active = fold(status.owner_name), self._session_account, self.vault.active_account_id()
        names = {a["id"]: fold(a["last_owner_name"]) for a in self.vault.accounts()}
        same = [account_id for account_id, name in names.items() if owner and name == owner]
        if same:
            return next((a for a in (mine, active) if a in same), same[0])
        if mine in names and (not owner or not names[mine]):
            return mine
        nameless = [account_id for account_id, name in names.items() if not name]
        if nameless == [active] and (owner or len(names) == 1):
            return active
        return None

    def _reset_posts(self) -> None:
        self._posts = self._failed_runs = self._survey_posts = 0

    def _remember(self, status: PortalStatus) -> None:
        online = self.facts.internet["online"]
        usable = status.authenticated or status.login_page or status.survey
        self._portal_misses = 0 if online or usable else self._portal_misses + 1
        if not status.authenticated:
            if status.login_page:
                self._session_account = self._open_owner = None
                self._maybe_open = False
            return
        self._open_owner, self._maybe_open = fold(status.owner_name), True
        self._open_while_offline = not online
        account_id = self._session_account = self._session_owner(status)
        if account_id and account_id == self.vault.active_account_id():
            self._reset_posts()
        primary, social = status.primary_package(), status.social_package()
        if account_id:
            try:
                self._cache_quota(account_id, status.owner_name, primary, social)
            except OSError:
                _logger.exception("Kota kaydedilemedi")
        if primary and not self._low_quota_notified:
            left = primary.remaining_mb / 1024.0
            if left <= self.vault.settings()["low_quota_warn_gb"]:
                self._low_quota_notified = True
                self.notify("warn", "Kotanız azaldı", f"Genel kotanızdan {f'{left:.2f}'.replace('.', ',')} GB kaldı.")

    def _cache_quota(self, account_id: str, owner: str, primary: Any, social: Any) -> None:
        known = next((a for a in self.vault.accounts() if a["id"] == account_id), None)
        if known is None:
            return
        if primary is None:
            if owner and known["last_owner_name"] != owner:
                self.vault.cache_account_info(account_id, owner)
            return
        unchanged = known["last_remaining_mb"] == round(primary.remaining_mb, 2) and known["last_owner_name"] == owner
        if not unchanged or self._clock() - (known["last_sync"] or 0) >= CACHE_SECONDS:
            self.vault.cache_account_info(account_id, owner, primary.remaining_mb, primary.total_mb)
        self.vault.record_quota(
            account_id, primary.total_mb, primary.remaining_mb, social.remaining_mb if social else None
        )
