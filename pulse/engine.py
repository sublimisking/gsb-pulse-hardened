"""Operations: login, kick, logout, account switch, Wi-Fi, WARP, and Auto-Pilot."""

from __future__ import annotations

from dataclasses import replace
import logging
from typing import Any

from pulse.intent import (
    LOGIN_GAP_SECONDS, SURVEY_REASON, SURVEY_SILENT_SECONDS, Event, autopilot_action, known_captive, network_kind,
    pause_reason,
)
from pulse.monitor import CHECK_LIMIT, SURVEY_TITLE, Monitor, PendingKick
from pulse.portal.client import MSG_NOT_ACCEPTED, MSG_SURVEY, KickTicket, LoginResult
from pulse.portal.parsing import PortalStatus, fold
from pulse.store.vault import Credentials, DecryptError
from pulse.system.wifi import normalize_bssid
from pulse.version import APP_NAME
from pulse.worker import Backoff, Command, Result

RAPID_TAKEOVER_SECONDS = 120.0
TIMER_NOTIFY_AFTER = 3
TIMER_LIMIT_SECONDS = 900.0
TIMER_GRACE_SECONDS = 180.0  # for a Wi-Fi gap, or for the network to come back after sleep
SLEEP_GAP_SECONDS = 60.0  # no round for this long: the PC was asleep
MAX_UNVERIFIED_POSTS = 6
UNVERIFIED_POSTS_PER_RUN = 2
MAX_UNVERIFIED_SURVEY_POSTS = 3  # on top: a survey proves nothing, so the two limits together bound every pattern
MANY_POSTS = 40
RECENT_SECONDS = 86400.0

PAUSED_BY_LOGOUT = (
    "Oturumu kapattınız. Siz Bağlan'a basana kadar bağlanılmaz. Ama Wi-Fi'ye yeniden katılırsanız ya da "
    "uygulama veya bilgisayar yeniden açılırsa kendiliğinden bağlanılabilir."
)
PAUSED_BY_REJECTION = (
    "Giriş sayfası bu hesabın bilgilerini kabul etmedi. Hesabınız kilitlenmesin diye otomatik bağlanma durdu; "
    "bilgileri düzeltip kaydedin ya da yeniden deneyin."
)
WAITING_AFTER_POST = (
    "Giriş onaylanmadı: giriş sayfası yoğun ya da şifre yanlış olabilir. Uygulama bir süre sonra yeniden deneyecek; "
    "tekrarlanırsa şifrenizi kontrol edin."
)
STOPPED_AFTER_POSTS = (
    "Giriş birkaç denemede onaylanmadı: giriş sayfası yoğun ya da şifre yanlış olabilir. Otomatik bağlanma durdu; "
    "şifrenizi kontrol edin ya da daha sonra yeniden deneyin."
)
YIELDED = (
    "Başka bir cihazınız bağlı. İki cihaz birbirini atmasın diye otomatik bağlanma bekliyor. "
    "Bu bilgisayara geçmek için Bu bilgisayara geç düğmesine basın."
)
YIELDED_SOON = (
    "Bağlandıktan kısa süre sonra başka bir cihaz oturumu aldı (o cihazda da otomatik bağlanma "
    "açık olabilir). İki cihaz birbirini atmasın diye otomatik bağlanma bekliyor."
)

INTERNET_WAIT_SECONDS = 45.0
WAITING_FOR_INTERNET = "Giriş yapıldı, internet açılıyor…"
NO_INTERNET_YET = "Giriş yapıldı ama internet henüz gelmedi."
NO_QUOTA_LEFT = "Giriş yapıldı ama genel kotanız bitmiş, bu yüzden internet açılmıyor."
WAIT_SKIPPED = "Giriş yapıldı, internetin gelmesi beklenmedi."

_logger = logging.getLogger("pulse")


class Engine(Monitor):
    """Every operation, and the background steps that start them."""

    def __init__(self, **ports: Any) -> None:
        super().__init__(**ports)
        self._greeting: tuple[LoginResult, bool, float] | None = None  # a login not announced yet
        self._warp_off = False  # we paused it and owe a reconnect
        self._last_try = self._last_connected = float("-inf")
        self._timer_backoff = Backoff(15, 30, 60, 120, 300)
        self._timer_round = self._awake_since = self._mono()
        self._away_since: float | None = None
        self._check_backoff = Backoff(5, 15, 60)
        self._check_token: object = None
        self._stuck_checks = 0
        self._wifi_backoff = Backoff(30, 60, 120, 300, 600)
        self._probe_backoff = Backoff(60, 120, 300)
        self._steps = [(step, Backoff(5, 15, 60)) for step in (self._timer_step, self._check_step, self._autopilot_step)]

    def _operation_started(self) -> None:
        self._next_check = float("-inf")  # look again right after, unless the operation does so itself

    def _on_stop(self) -> None:
        self._restore_warp()

    # -- background steps

    def _logout_due(self) -> bool:
        at = self._logout_at
        return at is not None and self._clock() >= at

    def _timer_step(self) -> None:
        now = self._mono()
        if now - self._timer_round > SLEEP_GAP_SECONDS:
            self._awake_since, self._away_since = now, None
        self._timer_round = now
        if not (self._left_wifi or network_kind(self.facts.wifi, self.vault.settings()["target_ssid"]) == "foreign"):
            self._away_since = None
        elif self._away_since is None:
            self._away_since = now
        if not self._logout_due():
            return
        overdue, awake = self._clock() - self._logout_at, now - self._awake_since
        if overdue - (awake if awake < TIMER_GRACE_SECONDS else 0.0) > TIMER_LIMIT_SECONDS:
            self._drop_timer("süresi dolalı 15 dakikadan fazla oldu")
        elif self._away_since is not None:
            if now - self._away_since >= TIMER_GRACE_SECONDS:
                self._drop_timer("bilgisayar yurdun Wi-Fi'sinden ayrıldı")
        elif self._timer_backoff.ready(self._mono()):
            self._execute(Command(self._timed_logout, "Oturum kapatılıyor…"))

    def _drop_timer(self, reason: str) -> None:
        """The logout cannot be done any more; Auto-Pilot goes on as if there had been no timer."""
        self.set_logout_time(None)
        message = f"Zamanlayıcı iptal edildi: {reason}."
        self.log.add("warn", message)
        self.notify("warn", "Zamanlayıcı iptal edildi", message)
        self.publish()

    def _check_step(self) -> None:
        now = self._mono()
        if self._checking:
            # Slower each time, because a hung thread cannot be ended.
            if now - self._check_started < 1.5 * CHECK_LIMIT * 2 ** min(self._stuck_checks, 4):
                return
            _logger.warning("Ağ denetimi yanıt vermiyor, yenisi başlatılıyor")
            with self._lock:
                self._generation += 1  # whatever it still reports is stale
                self._stuck_checks += 1
        elif now < self._next_check or not self._check_backoff.ready(now):
            return
        self._next_check = now + self._interval()
        self._checking, self._check_started, self._check_token = True, now, object()
        token = self._check_token
        try:
            self._spawn(lambda: self._background_check(token))
        except BaseException:
            self._checking = False
            raise

    def _background_check(self, token: object) -> None:
        error = None
        try:
            self.look()
        except Exception as caught:
            error = caught
        if token is not self._check_token:
            return
        self._checking, self._stuck_checks = False, 0
        if error:
            self._check_backoff.fail(self._mono())
            _logger.error("Ağ denetimi başarısız", exc_info=error)
        else:
            self._check_backoff.reset()
        self.publish()
        self.wake()

    def _autopilot_step(self) -> None:
        """Decides once per completed check."""
        if not self._fresh:
            return
        self._fresh = False
        if self.watch_other_app():
            return
        now = self._mono()
        with self._lock:
            ready = self._intent.allows(now)
            survey = not ready and pause_reason(self._intent) == SURVEY_REASON  # no login, but it may look or join
            allowed = (ready or survey) and not self._open_kick() and not self._logout_due()
            facts = self.facts
        settings = self.vault.settings()
        if allowed and self.vault.active_account_id() and now - self._last_try >= LOGIN_GAP_SECONDS:
            action = autopilot_action(settings, facts)
            if survey and action not in ("probe", "wifi"):
                return
            if action == "login" or (action == "probe" and self._probe_backoff.ready(now)):
                self._last_try = now
                direct = known_captive(settings, facts)
                self._execute(Command(lambda: self._auto_login(direct), "Giriş sayfasına bakılıyor…", preemptible=True))
            elif action == "wifi" and self._wifi_backoff.ready(now):
                message = f"{settings['target_ssid']} ağına bağlanılıyor…"
                self._execute(Command(self._auto_wifi, message, preemptible=True))

    def _auto_login(self, direct: bool) -> None:
        """`direct`: a GSB network known by name says captive, so `login()` does the looking itself."""
        try:
            creds = self.vault.credentials()
        except DecryptError as error:
            self._move(Event.PASSWORD_REJECTED, reason="credentials_unreadable", message=str(error))
            self.log.add("error", str(error))
            return
        if creds is None:
            return
        settings = self.vault.settings()
        logged_in = False
        try:
            self._pause_warp(settings["pause_warp_for_login"])
            if not direct or self._maybe_open or self._survey_known:
                status = self._read_portal()  # the session may be back, or was hidden by WARP
                self.update(portal=status)
                new_survey = self._watch_survey(status)
                self._remember(status)
                if new_survey:
                    self._tell_survey()
                if status.authenticated:
                    return
                if not self._intent.allows(self._mono()):  # the survey, or the wait after it
                    self._probe_backoff.fail(self._mono())
                    return
                if not direct and not status.login_page:
                    self._probe_backoff.fail(self._mono())
                    return
            self.log.add("info", "Otomatik bağlan: giriş sayfası açıldı, diğer cihazın bağlantısı kesilmeden giriş deneniyor…")
            result = self._sign_in(creds, settings, unattended=True)
            if result.status == "unreachable" and not result.posts:
                self._probe_backoff.fail(self._mono())
            else:
                self._probe_backoff.reset()
            logged_in = self._settle(result, creds, "autopilot")["ok"]
            self._warp_off |= logged_in and settings["auto_warp"]
        except Exception:
            self._move(Event.FAILED)
            raise
        finally:
            self._restore_warp(logged_in)
        if logged_in:
            self._announce({})
            self.look(portal=False)

    def _session_ended(self) -> bool:
        """The last open session must be gone although no login page could be read yet.

        With quota left, a captive answer means that; without quota, or if the session was seen open since the
        internet stopped, it does not.
        """
        account_id = self._session_account or self.vault.active_account_id()
        left = next((a["last_remaining_mb"] for a in self.vault.accounts() if a["id"] == account_id), None)
        return (
            self._portal_misses >= 2 and not self._open_while_offline and (left or 0) > 0
            and known_captive(self.vault.settings(), self.facts)
        )

    def _auto_wifi(self) -> None:
        result = self._join_target(self.vault.settings())
        self.log.add("info" if result["ok"] else "warn", result["message"])
        if result["ok"]:
            self._wifi_backoff.reset()
        else:
            self._wifi_backoff.fail(self._mono())

    def _join_target(self, settings: dict[str, Any]) -> Result:
        """The preferred modem if it is in range, otherwise the target network by name."""
        target, wanted = settings["target_ssid"], normalize_bssid(settings["preferred_bssid"])
        if wanted:
            in_range = self.wifi.scan(active=True)["aps"]
            if any(ap["bssid"] == wanted and ap["ssid"].lower() == target.lower() for ap in in_range):
                result = self.wifi.connect_ap(target, wanted, target_ssid=target)
                if result["ok"]:
                    return result
        return self.wifi.connect(target, target_ssid=target)

    # -- WARP

    def _pause_warp(self, wanted: bool = True) -> None:
        """Call inside a `try` whose `finally` calls `_restore_warp`."""
        if not wanted or self.warp.status()["state"] not in ("connected", "connecting"):
            return
        self.progress("Giriş için WARP kısa süre duraklatılıyor…")
        with self._lock:
            self._warp_off = True
        self.warp.disconnect(wait=3.0)
        self._sleep(0.5)

    def _restore_warp(self, wait: bool = False) -> None:
        """Also turns it on for `auto_warp`. Without a session it cannot connect yet, so there is no wait then."""
        with self._lock:
            owed, self._warp_off = self._warp_off, False
        if not owed:
            return
        try:
            self.progress("Cloudflare WARP açılıyor…")
            result = self.warp.connect(wait=5.0 if wait and not self._stopping.is_set() else 0.0)
            self.log.add("info" if result["ok"] else "warn", result["message"])
        except Exception:
            _logger.exception("WARP yeniden açılamadı")

    # -- login

    def connect(self, account_id: str | None = None, *, takeover: bool = False) -> Result:
        return self.call(
            lambda: self._connect(account_id, takeover=takeover), "Ağ durumu kontrol ediliyor…",
            busy_message="Başka bir bağlantı işlemi zaten sürüyor.",
        )

    def resolve_kick(self, confirm: bool, remember_auto: bool = False) -> Result:
        if not confirm:
            with self._lock:
                self._kick = None
                self._move(Event.FAILED, reason="kick_cancelled")
            self.log.add("info", "Vazgeçtiniz, diğer cihaz bağlı kaldı.")
            self.publish()
            return {"ok": False, "status": "cancelled", "message": "İşlem iptal edildi, diğer cihaz bağlı kaldı."}

        def run() -> Result:
            kick = self._kick
            if remember_auto:
                self.vault.update_settings({"other_device_policy": "auto"})
                self.log.add("info", "Tercih kaydedildi: başka cihaz bağlıysa artık sormadan geçilecek.")
            return self._connect(kick.account_id if kick else None, confirmed=True, ticket=kick.ticket if kick else None)

        return self.call(run, "Diğer cihazın bağlantısı kapatılıyor…")

    def switch_account(self, account_id: str) -> Result:
        return self.call(lambda: self._switch(account_id), "Hesap değiştiriliyor…")

    def _switch(self, account_id: str) -> Result:
        if self.vault.credentials(account_id) is None:
            return {"ok": False, "message": "Hesap bulunamadı."}
        logged_out = False
        try:
            maybe_open = self.facts.portal.authenticated or self._open_owner is not None
            if maybe_open and self._session_account != account_id:
                self._pause_warp()
                closed = self.portal.logout()
                if not closed.confirmed:
                    message = f"Hesap değiştirilmedi: {closed.message}"
                    self.log.add("error", message)
                    return {"ok": False, "status": "error", "message": message}
                self._session_closed()
                logged_out = True
            return self._connect(account_id, switching=True, logged_out=logged_out)
        finally:
            self._restore_warp()

    def _connect(
        self, account_id: str | None, *, takeover: bool = False, confirmed: bool = False,
        ticket: KickTicket | None = None, switching: bool = False, logged_out: bool = False,
    ) -> Result:
        creds = self.vault.credentials(account_id)
        if creds is None:
            return {
                "ok": False, "status": "no_account",
                "message": "Kayıtlı hesap yok. Önce Hesap ekle düğmesiyle GSB hesabınızı ekleyin.",
            }
        with self._lock:
            self._kick = None
            self._move(Event.USER_CONNECT)
        if self._logout_due():  # a logout that keeps failing; the user has just decided otherwise
            self.set_logout_time(None)
        if creds.account_id != self.vault.active_account_id():
            self.vault.set_active_account(creds.account_id)
            self._reset_posts()
        settings = self.vault.settings()
        if takeover:
            settings["other_device_policy"] = "auto"
        logged_in = False
        try:
            self._pause_warp(settings["pause_warp_for_login"])
            if not confirmed:
                failure = self._switch_wifi(settings)
                if failure:
                    return failure
            result = self._sign_in(
                creds, settings, confirmed=confirmed, ticket=ticket, switching=switching, logged_out=logged_out
            )
            answer = self._settle(result, creds, "account_switch" if switching else "user", settings)
            logged_in = answer["ok"]
            self._warp_off |= logged_in and settings["auto_warp"]
        except Exception:
            self._move(Event.FAILED)
            raise
        finally:
            self._restore_warp(logged_in)
        if logged_in:
            answer = self._announce(answer)  # after WARP is back, it can interrupt the internet itself
            self.look(portal=False)
        return answer

    def _switch_wifi(self, settings: dict[str, Any]) -> Result | None:
        """Join the target network when the portal is not reachable on this one."""
        wifi, target = self.wifi.status(), settings["target_ssid"]
        self.update(wifi=wifi)
        if not settings["auto_switch_wifi"] or wifi["ssid"].lower() == target.lower():
            return None
        if self.portal.status(timeout=2.5).reachable:
            return None
        self.progress(f"{target} ağına bağlanılıyor…")
        result = self._join_target(settings)
        self.log.add("info" if result["ok"] else "warn", result["message"])
        if not result["ok"]:
            return {"ok": False, "status": "wifi_failed", "message": result["message"]}
        self._sleep(1.2)
        return None

    def _sign_in(
        self, creds: Credentials, settings: dict[str, Any], *, unattended: bool = False, confirmed: bool = False,
        ticket: KickTicket | None = None, switching: bool = False, logged_out: bool = False,
    ) -> LoginResult:
        portal, self._last_try = self.portal, self._mono()
        hooks = {"on_progress": self.progress, "cancelled": self._interrupt.is_set}
        limit = None
        # A click always tries everything.
        survey_open = self._mono() - self._survey_seen_at < SURVEY_SILENT_SECONDS
        maybe_open = unattended and (survey_open or (self._maybe_open and not self._session_ended()))
        if unattended and not creds.verified:
            limit = min(UNVERIFIED_POSTS_PER_RUN, max(0, MAX_UNVERIFIED_POSTS - self._posts))
            if self._survey_posts >= MAX_UNVERIFIED_SURVEY_POSTS:
                limit = 0

        def attempt() -> LoginResult:
            if confirmed:
                result = portal.kick_and_login(creds, ticket, **hooks)
            else:
                result = portal.login(
                    creds, retries=settings["aggressive_retries"], peak_mode=settings["peak_hour_mode"],
                    max_posts=limit, maybe_open=maybe_open, **hooks,
                )
                if result.kick and not unattended and settings["other_device_policy"] == "auto":
                    self.log.add("info", "Başka cihaz bağlı, sormadan bu bilgisayara geçiliyor…")
                    before = result
                    result = portal.kick_and_login(creds, result.kick, **hooks)
                    result.silent_rejections += before.silent_rejections
                    result.posts += before.posts
                    result.accepted |= before.accepted
            self.log.redactor.add(result.owner_name)
            return result

        result = attempt()
        if not self._is_foreign(creds.account_id, result, switching, after_logout=logged_out):
            return result
        if unattended:  # leave the open session alone; `_remember` finds out whose it is
            result.status, result.message = "already_connected", "Oturumunuz zaten açık."
            return result
        self.progress("Önceki hesabın oturumu kapatılıyor…")
        closed = portal.logout()
        if not closed.confirmed:
            return LoginResult("error", f"Giriş sayfasında başka bir hesabın oturumu açık ve kapatılamadı: {closed.message}")
        self._session_closed()
        result = attempt()
        if self._is_foreign(creds.account_id, result, switching, after_logout=True):
            return LoginResult(
                "error", "Giriş yapıldı ama giriş sayfası başka bir hesabın oturumunu gösteriyor. Yeniden deneyin."
            )
        return result

    def _is_foreign(self, account_id: str, result: LoginResult, switching: bool, after_logout: bool = False) -> bool:
        """Whether the open session belongs to someone else than this account."""
        if result.status not in ("connected", "already_connected"):
            return False
        names = {a["id"]: fold(a["last_owner_name"]) for a in self.vault.accounts()}
        owner, known = fold(result.owner_name), names.pop(account_id, "")
        mine = self._session_account == account_id
        if owner and known == owner:
            return False
        if after_logout:  # our password opened it, also if another account shows the same name
            return result.status != "connected"
        if owner and owner in names.values():
            return True
        if owner and known:
            return True
        if result.status == "connected":
            return bool(owner) and owner == self._open_owner and not mine
        return not mine and (switching or self._session_account is not None)

    def _settle(
        self, result: LoginResult, creds: Credentials, source: str, settings: dict[str, Any] | None = None
    ) -> Result:
        """Turn a login result into the next intent, the log line and the answer. No `settings`: unattended."""
        status, message = result.status, result.message
        unattended = settings is None
        is_open = status in ("connected", "already_connected")
        if unattended and not is_open:  # an open session is no rejection, whoever owns it
            self._posts += result.posts - result.survey_after_post
            self._survey_posts += result.survey_after_post
        if result.accepted or status == "connected":
            self._reset_posts()
            try:
                self.vault.mark_password_verified(creds)
            except OSError:
                _logger.exception("Hesap bilgisi kaydedilemedi")
            creds = replace(creds, verified=True)
        if is_open:
            self._logged_in(result, creds.account_id, unattended)
            return {"ok": True, "status": status, "message": message, "kicked": result.kicked}
        if status == "cancelled":
            self._slow_down(result, creds)
            return {"ok": False, "status": status, "message": message}
        level = "error"
        if result.kick or status == "other_device_connected":
            level = "warn"
            if unattended:
                rapid = self._mono() - self._last_connected < RAPID_TAKEOVER_SECONDS
                message = YIELDED_SOON if rapid else YIELDED
                self._move(Event.OTHER_DEVICE, message=message)
            elif result.kick and settings["other_device_policy"] == "ask":
                kick = PendingKick(creds.account_id, result.kick, source)
                with self._lock:
                    self._kick = kick
                self.log.add("warn", "Başka bir cihazınız bağlı, sizden onay bekleniyor.")
                self.emit("kick_prompt", self._kick_info(kick))
                return {
                    "ok": False, "status": status, "message": message, "device_summary": kick.ticket.device_summary,
                }
            else:
                if result.kick:
                    message = "Başka bir cihazınız bağlı. Ayarınız Dokunma olduğu için o cihaz bağlı kaldı."
                self._move(Event.FAILED, reason="other_device_connected")
            status = "other_device_connected"
        elif status == "invalid_credentials" and message != MSG_NOT_ACCEPTED:
            self._move(Event.PASSWORD_REJECTED, reason="password_rejected", message=PAUSED_BY_REJECTION)
        elif status == "survey_required":
            level = "warn"
            self._wait_for_survey(result, creds, unattended)
        else:
            level = "warn" if status == "captcha_required" else "error"
            self._move(Event.FAILED, reason=status)
            self._slow_down(result, creds)
        self.log.add(level, message)
        return {"ok": False, "status": status, "message": message}

    def _survey_wait(self, creds: Credentials) -> str:
        if not creds.verified and self._survey_posts >= MAX_UNVERIFIED_SURVEY_POSTS:
            return "survey_stop"
        return f"survey_{min(max(self._survey_posts, 1), 3)}"

    def _wait_for_survey(self, result: LoginResult, creds: Credentials, unattended: bool) -> None:
        """The password is not marked as proven: the portal may show the survey whatever password was sent."""
        with self._lock:
            is_new, self._survey_known = not self._survey_known, True
            self._survey_seen_at = self._mono()
            self._move(Event.SURVEY, reason=self._survey_wait(creds) if result.posts else "", message=result.message)
            self.update(portal=PortalStatus(True, False, survey=True, fetched_at=self._clock()))
            self._portal_at = self._mono()
        if is_new and unattended:
            self.notify("warn", SURVEY_TITLE, result.message)

    def _slow_down(self, result: LoginResult, creds: Credentials) -> None:
        """Longer waits after password POSTs without success; a cooldown already running only gets longer."""
        verified = creds.verified
        if not verified and self._posts >= MAX_UNVERIFIED_POSTS:
            self._move(Event.PASSWORD_REJECTED, reason="not_accepted_stopped", message=STOPPED_AFTER_POSTS)
            return
        if self._survey_wait(creds) == "survey_stop":
            self._move(Event.SURVEY, reason="survey_stop", message=MSG_SURVEY)
            return
        if not result.posts:
            return
        if verified and self._posts >= MANY_POSTS:
            recent = self._clock() - self.vault.last_success(creds.account_id) < RECENT_SECONDS
            reason = "many_posts_recent" if recent else "many_posts"
        elif verified and not result.silent_rejections:
            return
        else:
            self._failed_runs += 1
            reason = f"overload_{min(self._failed_runs, 3)}" if verified else f"unverified_{min(self._failed_runs, 2)}"
        self._move(Event.FAILED, reason=reason, message=WAITING_AFTER_POST)

    def _logged_in(self, result: LoginResult, account_id: str, unattended: bool) -> None:
        was_open = (self.facts.portal.authenticated or self._maybe_open) and not self._session_ended()
        is_new = result.status == "connected" and (result.was_closed or result.kicked or not was_open)
        with self._lock:
            self._kick = None
            self._move(Event.LOGGED_IN)
            self._survey_known = False
        self._last_connected = self._mono()
        if result.status == "connected":
            self._session_account = account_id
            if is_new:
                self.traffic.reset_session()
            try:
                self.vault.cache_account_info(account_id, owner_name=result.owner_name)
            except OSError:
                _logger.exception("Hesap bilgisi kaydedilemedi")
        status = self._read_portal()
        read = status.authenticated
        if not read:  # the login page said so a moment ago; read the quota at the next check
            status = PortalStatus(True, True, owner_name=result.owner_name, fetched_at=self._clock())
        self.update(portal=status)
        self._portal_at = self._mono() if read else float("-inf")
        self._remember(status)
        notify = is_new or not (result.status == "connected" or was_open or unattended)
        self._greeting = (result, notify, self._last_connected)

    def _announce(self, answer: Result) -> Result:
        """Say "connected" only once the internet answers; the portal accepting the login is not that."""
        greeting, self._greeting = self._greeting, None
        if greeting is None:
            return answer
        result, notify, since = greeting
        problem = self._wait_for_internet(since)
        if problem:
            self.log.add("warn", problem)
            if notify and problem != WAIT_SKIPPED:
                self.notify("warn", APP_NAME, problem)
            return {**answer, "message": problem, "online": False}
        self.log.add("success", result.message)
        if notify:
            self.notify("success", APP_NAME, result.message)
        return answer

    def _wait_for_internet(self, since: float) -> str:
        """Empty once online, else why not. A waiting command (logout) or shutdown ends the wait."""
        while True:
            if self.probes.check_internet()["online"]:
                self.log.add("info", f"İnternet girişten {self._mono() - since:.0f} saniye sonra geldi.")
                return ""
            package = self.facts.portal.primary_package()
            if package and package.remaining_mb <= 0:
                return NO_QUOTA_LEFT
            if self._interrupt.is_set() or self._queued or self._after:
                return WAIT_SKIPPED
            if self._mono() - since >= INTERNET_WAIT_SECONDS:
                return NO_INTERNET_YET
            self.progress(WAITING_FOR_INTERNET)
            self._sleep(1.0)

    # -- logout

    def logout(self) -> Result:
        return self.call(self._logout, "Oturum kapatılıyor…", patient=True)

    def _session_closed(self) -> None:
        self._session_account = self._open_owner = None
        self._maybe_open = False
        self.update(portal=PortalStatus(True, False, login_page=True, fetched_at=self._clock()))

    def _logout(self, timed: bool = False) -> Result:
        with self._lock:
            self._kick = None
            if not timed:  # also if it fails: the user wants to be out
                self._move(Event.LOGOUT, message=PAUSED_BY_LOGOUT)
        try:
            self._pause_warp()
            result = self.portal.logout()
        finally:
            self._restore_warp()
        self.log.add("info" if result.confirmed else "error", result.message)
        if result.confirmed:
            if timed and not result.had_session and not self._timer_backoff.failures:
                self._drop_timer("açık bir oturum yoktu")
            else:
                self._move(Event.LOGOUT, message=PAUSED_BY_LOGOUT)
            self._session_closed()
            self.set_logout_time(None)
            self.look(portal=False)
        return {"ok": result.confirmed, "message": result.message}

    def set_logout_time(self, at: float | None) -> None:
        with self._lock:
            self._logout_at = at
            self._timer_backoff.reset()

    def _timed_logout(self) -> None:
        """The time stays set until the portal confirms the logout or `_timer_step` drops it.

        Auto-Pilot is held back by the due time itself and paused only by a logout that worked.
        """
        self.log.add("info", "Zamanlayıcının süresi doldu, oturum kapatılıyor…")
        try:
            result = self._logout(timed=True)
        except Exception:
            self._timer_backoff.fail(self._mono())
            raise
        if result["ok"]:
            return
        self._timer_backoff.fail(self._mono())
        if self._timer_backoff.failures == TIMER_NOTIFY_AFTER:
            self.notify(
                "warn", "Oturum kapatılamadı", f"{result['message']} Kısa bir süre daha denenecek."
            )

    # -- accounts

    def account_changed(self, account_id: str) -> None:
        if account_id == self.vault.active_account_id():
            with self._lock:
                self._reset_posts()
                self._move(Event.ACCOUNT_CHANGED)
        self.publish()
        self.wake()

    def account_deleted(self, account_id: str, was_active: bool) -> None:
        with self._lock:
            if self._kick and self._kick.account_id == account_id:
                self._kick = None
            if self._session_account == account_id:
                self._session_account = None
        self.account_changed((self.vault.active_account_id() or "") if was_active else account_id)
