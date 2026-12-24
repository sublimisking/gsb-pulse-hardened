"""Portal protocol: status, login, kick, logout."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as RaceTimeout
from dataclasses import dataclass, field
import logging
import random
import ssl
import time
from typing import Protocol
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter

from . import parsing
from .parsing import KickForm, PortalStatus
from .tls import ContextFactory, context_factories, is_certificate_error

BASE_URL = "https://wifi.gsb.gov.tr"
LOGIN, CHECK, INDEX = "/login.html", "/j_spring_security_check", "/index.html"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

MAX_HOPS = 5
MAX_REJECTED_POSTS = 2
MAX_KICKS = 2
KICK_RETRIES = 4
KICK_SETTLE_SECONDS = 1.5
KICK_WINDOW_SECONDS = 10.0
TICKET_SECONDS = 90.0

MSG_TLS = (
    "Giriş sayfasının gerçek olduğu doğrulanamadı (sahte bir Wi-Fi ağı ya da yanlış bilgisayar saati olabilir). "
    "Güvenliğiniz için şifreniz gönderilmedi."
)
MSG_WRONG_PASSWORD = "Kimlik numarası veya şifre yanlış."
MSG_NOT_ACCEPTED = "Giriş kabul edilmedi. Kimlik numarası veya şifre yanlış olabilir."
MSG_SURVEY = "Yurdun giriş sayfası sizden bir anket istiyor. Sayfayı tarayıcıda açıp anketi doldurun."
MSG_LOGOUT_SURVEY = (
    "Oturum kapatılamadı: giriş sayfası önce bir anket istiyor. "
    "Sayfayı tarayıcıda açıp anketi doldurun, sonra oturumu yeniden kapatın."
)
MSG_KICKED = "Diğer cihazın bağlantısı kapatıldı, internete bağlandınız."

_logger = logging.getLogger("pulse")

Progress = Callable[[str], None]
Cancelled = Callable[[], bool]


class Credentials(Protocol):
    """Anything with these two attributes and a masked repr, e.g. pulse.store.vault.Credentials."""

    @property
    def tc(self) -> str: ...
    @property
    def password(self) -> str: ...


@dataclass(frozen=True)
class KickTicket:
    """What a later kick needs. Holds portal cookies and form state, never the credentials."""

    device_summary: str
    created_at: float
    form: KickForm = field(repr=False)
    action_url: str = field(repr=False)
    referer: str = field(repr=False)
    cookies: requests.cookies.RequestsCookieJar = field(repr=False)


@dataclass
class LoginResult:
    status: str
    message: str
    owner_name: str = field(default="", repr=False)
    posted: bool = False  # the password may have reached the portal
    kicked: bool = False
    kick: KickTicket | None = None
    silent_rejections: int = 0  # password POSTs that ended back at the login form without an error text
    posts: int = 0  # all password POSTs that may have reached the portal
    accepted: bool = False  # a device-limit page proved the password, whatever came after it
    was_closed: bool = False  # a login page was seen, so no session was open before
    survey_after_post: bool = False  # a survey, not the login form, answered the last password POST


@dataclass(frozen=True)
class LogoutResult:
    confirmed: bool
    message: str
    had_session: bool = True


@dataclass(repr=False)
class _Page:
    status: int
    url: str
    text: str


class _NetworkError(Exception):
    """Retryable. `sent` is False only when the request certainly never left."""

    def __init__(self, *, timeout: bool = False, sent: bool = True) -> None:
        super().__init__()
        self.timeout, self.sent = timeout, sent


class _CertificateError(Exception):
    pass


class _ForeignHost(Exception):
    pass


class _Cancelled(Exception):
    pass


@dataclass(repr=False)
class _Run:
    """State of one login or kick call."""

    credentials: Credentials
    on_progress: Progress | None
    cancelled: Cancelled | None
    max_posts: int | None = None
    maybe_open: bool = False
    posts: int = 0
    kicked: bool = False
    unanswered_post: bool = False
    rejected_posts: int = 0
    accepted: bool = False
    was_closed: bool = False
    survey: bool = False  # the page after a kick was a survey
    logged: str = ""  # the last line shown in the app, so one attempt is listed once

    def step(self, message: str = "", detail: str = "") -> None:
        """`message` is for the user; `detail` names the technical step and goes to the log file only."""
        if self.cancelled and self.cancelled():
            raise _Cancelled
        if detail:
            _logger.info(detail, extra={"file_only": True})
        if message:
            if message != self.logged:
                self.logged = message
                _logger.info(message)
            if self.on_progress:
                self.on_progress(message)


class _Adapter(HTTPAdapter):
    def __init__(self, context: ssl.SSLContext) -> None:
        if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
            raise ValueError("TLS context must verify the certificate and the host name")
        self._context = context
        super().__init__()

    def init_poolmanager(self, *args, **kwargs) -> None:
        super().init_poolmanager(*args, ssl_context=self._context, **kwargs)

    def cert_verify(self, conn, url, verify, cert) -> None:
        # The context alone decides what is trusted; requests would add its own CA file.
        conn.cert_reqs = "CERT_REQUIRED"


class PortalClient:
    def __init__(
        self,
        base_url: str = BASE_URL,
        tls: Sequence[ContextFactory] | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        parts = urlsplit(base_url)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("The portal must be reached over https")
        self._origin = f"https://{parts.netloc}"
        self._host, self._port = parts.hostname, parts.port or 443
        self._tls = tuple(tls or context_factories())
        self._tls_index = 0  # last context that worked
        self._clock, self._sleep = clock, sleep
        self.last_error = ""  # for diagnostics: method, path, error type; no user data

    # -- transport

    def _session(self, cookies: requests.cookies.RequestsCookieJar | None = None) -> requests.Session:
        session = requests.Session()
        session.trust_env = False
        session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.7,en;q=0.5",
            "Connection": "keep-alive",
        })
        if cookies is not None:
            session.cookies.update(cookies)
        self._mount(session, self._tls_index)
        return session

    def _mount(self, session: requests.Session, index: int) -> None:
        """The only adapter: requests has no way to reach plain http or another host."""
        session.close()
        session.adapters.clear()
        session.mount(f"{self._origin}/", _Adapter(self._tls[index]()))

    def _resolve(self, target: str, current: str = "/") -> str:
        """Absolute portal URL for a link or redirect; http to the portal itself becomes https."""
        try:
            parts = urlsplit(urljoin(urljoin(f"{self._origin}/", current), target.strip()))
            host, port = parts.hostname, parts.port
        except ValueError:
            raise _ForeignHost from None
        allowed = {"https": (port or 443) == self._port, "http": port in (None, 80, self._port)}
        if host != self._host or not allowed.get(parts.scheme, False):
            self.last_error = "Yabancı adrese yönlendirme engellendi"
            raise _ForeignHost
        return f"{self._origin}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")

    def _request(self, session: requests.Session, method: str, url: str, timeout, **kwargs) -> requests.Response:
        """One request without redirects. A certificate error is raised before anything is sent,
        so trying the next verified context can never repeat a POST."""
        first = self._tls_index
        order = [first, *(i for i in range(len(self._tls)) if i != first)]
        what = f"{method} {urlsplit(url).path.split(';')[0]}"
        for index in order:
            if index != first:
                self._mount(session, index)
            try:
                response = session.request(method, url, timeout=timeout, allow_redirects=False, **kwargs)
            except requests.RequestException as exc:
                self.last_error = f"{what}: {type(exc).__name__}"
                if is_certificate_error(exc):
                    self.last_error = f"{what}: sertifika doğrulanamadı"
                    continue
                raise _NetworkError(
                    timeout=isinstance(exc, requests.Timeout),
                    sent=not isinstance(exc, requests.exceptions.ConnectTimeout),
                ) from None
            self._tls_index = index
            if response.status_code >= 400:
                self.last_error = f"{what}: HTTP {response.status_code}"
            return response
        raise _CertificateError

    def _get(self, session: requests.Session, target: str, timeout) -> _Page:
        """GET, checking every redirect hop."""
        url = self._resolve(target)
        for _ in range(MAX_HOPS):
            response = self._request(session, "GET", url, timeout)
            location = response.headers.get("Location")
            if not (300 <= response.status_code < 400 and location):
                return _Page(response.status_code, url, response.text)
            url = self._resolve(location, url)
        self.last_error = "Yönlendirme döngüsü"
        raise _NetworkError

    def _get_ok(self, session: requests.Session, target: str, timeout) -> _Page:
        page = self._get(session, target, timeout)
        if page.status >= 500:
            raise _NetworkError
        return page

    def _post(self, session, url: str, data: dict, referer: str, timeout, headers: dict | None = None):
        return self._request(session, "POST", url, timeout, data=data, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": referer,
            "Origin": self._origin,
            **(headers or {}),
        })

    def _race_login_page(self, timeout: tuple[float, float]) -> tuple[requests.Session, _Page]:
        """Two parallel GETs; the first healthy answer wins."""
        def probe() -> tuple[requests.Session, _Page]:
            session = self._session()
            try:
                return session, self._get_ok(session, LOGIN, timeout)
            except BaseException:
                session.close()
                raise

        def close_loser(future) -> None:
            if not future.cancelled() and future.exception() is None and future is not winner:
                future.result()[0].close()

        winner = None
        errors: list[Exception] = []
        pool = ThreadPoolExecutor(max_workers=2)
        futures = [pool.submit(probe), pool.submit(probe)]
        try:
            for future in as_completed(futures, timeout=sum(timeout) + 1.0):
                try:
                    result = future.result()
                except (_NetworkError, _CertificateError, _ForeignHost) as exc:
                    errors.append(exc)
                    continue
                winner = future
                return result
        except RaceTimeout:
            pass
        finally:
            for future in futures:
                future.add_done_callback(close_loser)
            pool.shutdown(wait=False, cancel_futures=True)
        for exc in errors:
            if not isinstance(exc, _NetworkError):
                raise exc
        raise _NetworkError(timeout=True)

    # -- status

    def status(self, *, timeout: float = 6.0) -> PortalStatus:
        try:
            with self._session() as session:
                status = self._read_status(session, timeout)
                if status.authenticated and not status.packages:
                    # Some nodes send the page before the quota rows are filled.
                    self._sleep(0.65)
                    try:
                        again = self._read_status(session, timeout)
                    except (_NetworkError, _CertificateError, _ForeignHost):
                        again = status
                    if again.packages:
                        status = again
        except _CertificateError:
            status = PortalStatus(False, False, error=(
                "Giriş sayfasının gerçek olduğu doğrulanamadı (sahte bir ağ ya da yanlış bilgisayar saati olabilir)."
            ))
        except _ForeignHost:
            status = PortalStatus(False, False, error="Giriş sayfası farklı bir adrese yönlendirdi.")
        except _NetworkError as exc:
            status = PortalStatus(False, False, error=(
                "Giriş sayfası zamanında yanıt vermedi." if exc.timeout else "Giriş sayfasına ulaşılamıyor."
            ))
        status.fetched_at = self._clock()
        return status

    def _read_status(self, session: requests.Session, timeout: float) -> PortalStatus:
        page = self._get(session, "/", timeout)
        if page.status >= 400:
            return PortalStatus(True, False, error=f"HTTP {page.status}")
        return parsing.parse_index_page(page.text, page.url)

    # -- login

    def login(
        self,
        creds: Credentials,
        *,
        retries: int = 6,
        peak_mode: bool = True,
        max_posts: int | None = None,
        maybe_open: bool = False,
        on_progress: Progress | None = None,
        cancelled: Cancelled | None = None,
    ) -> LoginResult:
        """Never kicks: a device limit is returned as `needs_kick_confirmation` with a ticket.

        `max_posts` limits the password POSTs of this call, lost answers included.
        `maybe_open`: the last known session was not seen closed, so nothing is posted before a login page.
        """
        run = _Run(creds, on_progress, cancelled, max_posts, maybe_open)
        return self._guarded(run, lambda run: self._login(run, retries, peak_mode))

    def kick_and_login(
        self,
        creds: Credentials,
        ticket: KickTicket | None,
        *,
        on_progress: Progress | None = None,
        cancelled: Cancelled | None = None,
    ) -> LoginResult:
        """Kick the other device and log in. An old ticket or a refused kick starts over once."""
        return self._guarded(_Run(creds, on_progress, cancelled), lambda run: self._kick_and_login(run, ticket))

    def _guarded(self, run: _Run, action: Callable[[_Run], LoginResult]) -> LoginResult:
        self.last_error = ""
        if not (run.credentials.tc or "").strip() or not run.credentials.password:
            return LoginResult("invalid_credentials", "Kimlik numarası veya şifre eksik.")
        try:
            result = action(run)
        except _Cancelled:
            result = LoginResult("cancelled", "Giriş iptal edildi.")
        except _CertificateError:
            result = LoginResult("ssl_error", MSG_TLS)
        except _ForeignHost:
            result = LoginResult(
                "error", "Giriş sayfası beklenmeyen harici bir adrese yönlendirdi (güvenlik için durduruldu)."
            )
        result.posts, result.posted, result.kicked = run.posts, run.posts > 0, run.kicked
        result.silent_rejections, result.accepted = run.rejected_posts, run.accepted
        result.was_closed = run.was_closed
        return result

    def _connected(self, run: _Run, status: PortalStatus) -> LoginResult:
        if run.kicked:
            return LoginResult("connected", MSG_KICKED, status.owner_name)
        if run.posts:
            return LoginResult("connected", "İnternete bağlandınız.", status.owner_name)
        return LoginResult("already_connected", "Oturumunuz zaten açık.", status.owner_name)

    def _survey(self, run: _Run) -> LoginResult:
        """The app never fills in or sends the survey."""
        return LoginResult("survey_required", MSG_SURVEY, survey_after_post=run.unanswered_post)

    def _login(self, run: _Run, retries: int, peak_mode: bool, limit_until: float | None = None) -> LoginResult:
        """`limit_until`: until then a device limit is the old session still clearing."""
        budget = max(1, retries)
        attempt = timeouts = 0
        while attempt < budget:
            attempt += 1
            extra = max(0, attempt - 2)
            timeout = (min(4.5, 2.5 + 0.5 * extra), min(8.0, 4.0 + 1.0 * extra))
            label = f"Giriş yapılıyor ({attempt}/{budget}. deneme)…"
            session = self._session()
            try:
                if run.unanswered_post:
                    run.step()
                    page = self._get_ok(session, INDEX, 5.0)
                    status = parsing.parse_index_page(page.text, page.url)
                    if status.authenticated:
                        return self._connected(run, status)
                    if status.survey:
                        return self._survey(run)
                    run.unanswered_post = False
                    run.was_closed |= status.login_page

                view_state = ""
                if peak_mode and timeouts >= 2 and not run.maybe_open:
                    run.step(label, f"Yoğun saat doğrudan giriş deneniyor (Deneme {attempt}/{budget})")
                else:
                    run.step(label, f"Portal kapısı açılıyor (Deneme {attempt}/{budget})")
                    if peak_mode and attempt >= 2:
                        session.close()
                        session, page = self._race_login_page(timeout)
                    else:
                        page = self._get_ok(session, LOGIN, timeout)
                    timeouts = 0
                    status = parsing.parse_index_page(page.text, page.url)
                    if status.authenticated:
                        return self._connected(run, status)
                    if parsing.has_captcha(page.text):
                        return LoginResult(
                            "captcha_required",
                            "Giriş sayfası ek bir doğrulama istiyor. Sayfayı tarayıcıda açıp girişi orada tamamlayın.",
                        )
                    if status.survey:
                        return self._survey(run)
                    if run.maybe_open and not status.login_page:
                        self.last_error = "Giriş sayfası yerine tanınmayan sayfa"
                        raise _NetworkError
                    run.maybe_open = False
                    run.was_closed |= status.login_page
                    view_state = parsing.extract_view_state(page.text)

                if run.max_posts is not None and run.posts >= run.max_posts:
                    return LoginResult("unreachable", "Giriş sayfası girişi onaylamadı.")
                run.step(label, f"Kimlik doğrulama gönderiliyor (Deneme {attempt}/{budget})")
                result = self._submit(run, session, view_state, timeout)
                if result is None:
                    run.rejected_posts += 1
                    _logger.warning("%d. deneme: giriş sayfası yeniden giriş ekranını gösterdi.", attempt)
                    if run.rejected_posts >= MAX_REJECTED_POSTS:
                        return LoginResult("invalid_credentials", MSG_NOT_ACCEPTED)
                    timeouts = 0  # it answers again, so the second try gets a proper login page
                    budget = max(budget, attempt + 1)
                elif result.kick and limit_until is not None and self._clock() < limit_until:
                    attempt -= 1
                    self._sleep(KICK_SETTLE_SECONDS)
                    continue
                else:
                    return result
            except _NetworkError as exc:
                timeouts += exc.timeout
                what = "zamanında yanıt gelmedi" if exc.timeout else "ağ hatası"
                _logger.warning("%d/%d. deneme olmadı: %s.", attempt, budget, what)
                _logger.info("Deneme %d/%d: %s", attempt, budget, self.last_error, extra={"file_only": True})
            finally:
                session.close()

            if attempt < budget:
                run.step()
                self._sleep(min(0.35 * 1.35 ** (attempt - 1), 2.4) + random.uniform(0.05, 0.28))
        return LoginResult("unreachable", f"{budget} denemede giriş sayfasından onay alınamadı.")

    def _submit(self, run: _Run, session: requests.Session, view_state: str, timeout) -> LoginResult | None:
        """Send the password once. None means the portal silently went back to the login form."""
        data = {"j_username": run.credentials.tc.strip(), "j_password": run.credentials.password, "submit": "Giriş"}
        if view_state:
            data["javax.faces.ViewState"] = view_state
        check_url = self._resolve(CHECK)
        try:
            response = self._post(session, check_url, data, self._resolve(LOGIN), timeout)
        except _NetworkError as exc:
            if exc.sent:
                run.posts += 1
                run.unanswered_post = True
            raise
        run.posts += 1
        run.unanswered_post = True  # cleared below once the outcome is known
        if response.status_code >= 500:
            raise _NetworkError

        location = response.headers.get("Location")
        if 300 <= response.status_code < 400 and location:
            target = self._resolve(location, check_url)
            parts = urlsplit(target)
            if any(m in f"{parts.path}?{parts.query}".lower() for m in parsing.WRONG_PASSWORD_URL_MARKERS):
                return LoginResult("invalid_credentials", MSG_WRONG_PASSWORD)
            page = self._get_ok(session, target, 6.0)
        else:
            page = _Page(response.status_code, check_url, response.text)

        status = parsing.parse_index_page(page.text, page.url)  # before any marker text
        if status.authenticated:
            return self._connected(run, status)
        if parsing.has_captcha(page.text):
            return LoginResult(
                "captcha_required",
                "Giriş sayfası ek bir doğrulama istiyor. Girişi tarayıcıda yapın.",
            )
        if parsing.is_limit_page(page.text, page.url):
            run.unanswered_post, run.accepted = False, True
            return self._limit_result(session, page)
        if status.survey:
            return self._survey(run)
        if parsing.has_wrong_password_text(page.text):
            return LoginResult("invalid_credentials", MSG_WRONG_PASSWORD)

        page = self._get_ok(session, INDEX, 5.0)
        verify = parsing.parse_index_page(page.text, page.url)
        if verify.authenticated:
            return self._connected(run, verify)
        if verify.survey:
            if status.login_page:  # the answer to the POST itself was the form
                run.unanswered_post = False
                run.rejected_posts += 1
            return self._survey(run)
        if status.login_page or verify.login_page:
            run.unanswered_post = False
            return None
        self.last_error = "Giriş sonrası tanınmayan sayfa"
        raise _NetworkError

    def _limit_result(self, session: requests.Session, page: _Page) -> LoginResult:
        form = parsing.parse_kick_form(page.text)
        try:
            action_url = self._resolve(form.action, page.url) if form else ""
        except _ForeignHost:
            action_url = ""
        if not action_url:
            return LoginResult(
                "other_device_connected", "Başka bir cihaz bağlı ama giriş sayfasında onu çıkaracak düğme bulunamadı."
            )
        return LoginResult(
            "needs_kick_confirmation",
            "Başka bir cihazınız bağlı. Bu bilgisayara geçmek için onayınız bekleniyor.",
            kick=KickTicket(form.device_summary, self._clock(), form, action_url, page.url, session.cookies.copy()),
        )

    # -- kick

    def _kick_and_login(self, run: _Run, ticket: KickTicket | None) -> LoginResult:
        if ticket and self._clock() - ticket.created_at > TICKET_SECONDS:
            _logger.info("Onay süresi dolduğu için baştan başlanıyor…")
            ticket = None
        accepted = False
        for _ in range(MAX_KICKS):
            if ticket is None:
                result = self._login(run, KICK_RETRIES, True)
                if result.kick is None:
                    return result
                ticket = result.kick
            run.step("Diğer cihazın bağlantısı kapatılıyor…")
            accepted = self._kick(run, ticket)
            ticket = None
            if accepted:
                run.kicked = True
                if run.survey:
                    return self._survey(run)
                run.step("Diğer cihazın bağlantısı kapanıyor…")
                limit_until = self._clock() + KICK_WINDOW_SECONDS
                self._sleep(KICK_SETTLE_SECONDS)
                result = self._login(run, KICK_RETRIES, True, limit_until)
                if result.kick is None:
                    return result
                ticket = result.kick
        if accepted:
            return LoginResult(
                "other_device_connected", "Diğer cihazın bağlantısı kapatılamadı."
            )
        return LoginResult("error", "Giriş sayfası diğer cihazın bağlantısını kapatmayı kabul etmedi.")

    def _kick(self, run: _Run, ticket: KickTicket) -> bool:
        """True if the portal accepted it; only the login afterwards proves it."""
        form = ticket.form
        data = {
            **form.hidden_inputs,
            "javax.faces.partial.ajax": "true",
            "javax.faces.partial.execute": "@all",
            "javax.faces.partial.render": "@all",
            "javax.faces.source": form.source_id,
            form.button_name: form.button_name,
        }
        if form.view_state:
            data["javax.faces.ViewState"] = form.view_state
        if form.form_name:
            data.setdefault(form.form_name, form.form_name)
        with self._session(ticket.cookies) as session:
            try:
                response = self._post(session, ticket.action_url, data, ticket.referer, 12.0, {
                    "Faces-Request": "partial/ajax",
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/xml, text/xml, */*; q=0.01",
                })
                _logger.info("Diğer cihazın bağlantısını kapatma isteği gönderildi (HTTP %d).", response.status_code)
                body = response.text
                if response.status_code >= 400 or "<error" in body.lower() or parsing.has_login_form(body):
                    return False
                target = parsing.extract_xml_redirect(body) or response.headers.get("Location")
                if not target:
                    return True
                target = self._resolve(target, ticket.action_url)
            except (_NetworkError, _ForeignHost):
                return False
            if urlsplit(target).path.split(";")[0] == LOGIN:
                return False
            try:
                page = self._get(session, target, 6.0)
                run.survey = page.status < 400 and parsing.parse_index_page(page.text, page.url).survey
            except (_NetworkError, _ForeignHost):
                pass
            return True

    # -- logout

    def logout(self) -> LogoutResult:
        self.last_error = ""
        try:
            with self._session() as session:
                return self._logout(session)
        except _CertificateError:
            return LogoutResult(False, "Oturum kapatılamadı: giriş sayfasının gerçek olduğu doğrulanamadı.")
        except _ForeignHost:
            return LogoutResult(False, "Giriş sayfası farklı bir adrese yönlendirdi.")
        except _NetworkError:
            return LogoutResult(False, "Oturum kapatılamadı: giriş sayfasına ulaşılamıyor.")

    def _logout(self, session: requests.Session) -> LogoutResult:
        page = self._get_ok(session, INDEX, 8.0)
        if parsing.has_login_form(page.text):
            return LogoutResult(True, "Zaten açık bir oturum yok.", had_session=False)
        if parsing.parse_index_page(page.text, page.url).survey:
            return LogoutResult(False, MSG_LOGOUT_SURVEY)
        form = parsing.parse_logout_form(page.text)
        if form is None:
            return LogoutResult(False, "Oturum kapatılamadı: giriş sayfasında kapatma düğmesi bulunamadı.")
        try:
            response = self._post(session, self._resolve(form.action, page.url), {
                "javax.faces.partial.ajax": "true",
                "javax.faces.source": form.source_id,
                "javax.faces.partial.execute": "@all",
                "javax.faces.ViewState": form.view_state,
                form.form_name: form.form_name,
                form.source_id: form.source_id,
            }, self._resolve(INDEX), 8.0, {
                "Accept": "text/xml, application/xml, */*; q=0.01",
                "Faces-Request": "partial/ajax",
                "X-Requested-With": "XMLHttpRequest",
            })
            refused = response.status_code >= 400 or "<error" in response.text.lower()
        except _NetworkError:
            refused = False  # the answer was lost; the check below decides

        for wait in (0.0,) if refused else (0.0, 1.0, 2.0):  # clearing may take a moment
            if wait:
                self._sleep(wait)
            try:
                page = self._get_ok(session, INDEX, 8.0)
                if parsing.has_login_form(page.text):
                    return LogoutResult(True, "Oturum kapatıldı.")
                if parsing.parse_index_page(page.text, page.url).survey:
                    return LogoutResult(False, MSG_LOGOUT_SURVEY)
            except _NetworkError:
                pass
        return LogoutResult(False, "Giriş sayfası oturumun kapandığını doğrulamadı.")
