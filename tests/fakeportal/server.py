"""Fake GSB captive portal and connectivity probe, both on 127.0.0.1."""

from __future__ import annotations

import secrets
import socket
import ssl
import struct
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, urlsplit

from . import pages
from .certs import Certs

TC = "10000000146"
PASSWORD = "Fake-Sifre.2026"
OWNER = "TEST KULLANICI"

LOGIN = "/login.html"
CHECK = "/j_spring_security_check"
INDEX = "/index.html"
LIMIT = "/maksimumCihazHakkiDolu.html"
SURVEY = "/anket.html"

FAILURES = ("timeout", "502", "503", "reset", "close", "tls_drop", "slow")


@dataclass
class Scenario:
    """Behaviour knobs; change them at any time."""

    lang: str = "tr"
    wrong_password: str = "redirect"  # redirect | page | silent
    require_viewstate: bool = True  # login POST only
    require_cookie: bool = True  # login POST only
    strict: bool = True  # kick/logout: refuse what a JSF server refuses
    captcha: str | None = None  # "login" (login page) | "result" (answer to the POST)
    survey: str | None = None  # "login" (before the login form) | "session" (instead of the main page) | "post" (only
    #                            as the answer to a login POST, before the password is checked)
    survey_left: int = 10**9  # it counts as filled in after this many views
    survey_every: int = 1  # "post" only: every n-th login POST gets it, the others are checked
    survey_style: str = "redirect"  # redirect (to its own address) | page
    announcement: bool = False  # without a session, / is a notice that mentions a survey
    kick_result: str = "ok"  # ok | error | login_redirect | login_302 | http500
    kick_redirect: str = INDEX
    release_delay: float = 0.0  # seconds the limit page stays after a kick
    logout_result: str = "ok"  # ok | error | http500 | ignored (answers ok, session stays)
    redirect_style: str = "relative"  # relative | https | http | offhost
    redirect_quote: str = '"'  # quote used in <redirect url=...>
    number_format: str = "dot"  # pages.NUMBER_FORMATS
    packages: list = field(default_factory=lambda: [("social", 5120.0, 4556.14), ("general", 32768.0, 20581.72)])
    quota_missing_loads: int = 0  # this many logged-in page renders lack quota rows
    session_time: str = ""  # override the language default
    remaining_time: str = ""
    hang_seconds: float = 30.0  # for "timeout" failures and the hanging probe
    kick_button_id: str = "maxForm:j_idt45"
    logout_button_id: str = "servisUpdateForm:j_idt127"


@dataclass(repr=False)
class Request:
    method: str
    path: str  # includes the query string
    headers: dict  # lower-cased names
    form: dict
    device: str
    session_id: str  # JSESSIONID sent by the client, "" if none or unknown

    def __repr__(self) -> str:
        form = {k: ("***" if k in ("j_username", "j_password") else v) for k, v in self.form.items()}
        return f"Request({self.method} {self.path} device={self.device} form={form})"


@dataclass
class _Failure:
    kind: str
    left: int
    method: str | None
    path: str | None
    after: bool
    seconds: float


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False

    def __init__(self, handler, owner, context: ssl.SSLContext | None = None) -> None:
        self.owner = owner
        self.context = context
        self.reset_sockets: set[int] = set()
        super().__init__(("127.0.0.1", 0), handler)

    def process_request_thread(self, request, client_address) -> None:
        sock = request
        try:
            if self.context is not None:
                if self.owner._take_tls_drop():
                    return
                sock.settimeout(30)
                sock = self.context.wrap_socket(sock, server_side=True)
            self.RequestHandlerClass(sock, client_address, self)
        except OSError:
            pass  # rejected certificate, client gone
        except Exception as exc:  # a bug in the fake itself must be visible to tests
            self.owner.errors.append(repr(exc))
        finally:
            try:
                if id(sock) not in self.reset_sockets:
                    sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            self.reset_sockets.discard(id(sock))
            sock.close()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def log_message(self, *args) -> None:  # never print requests
        pass

    def _send(self, status: int, headers: list, body: bytes) -> None:
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _serve(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        form = {}
        if self.headers.get("Content-Type", "").startswith("application/x-www-form-urlencoded"):
            form = dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))
        portal = self.server.owner
        failure, response = portal._handle(self.command, self.path, self.headers, form)
        if failure is not None:
            if failure.kind == "slow":
                portal._stopping.wait(failure.seconds)
            else:
                self.close_connection = True
                if failure.kind == "timeout":
                    portal._stopping.wait(failure.seconds)
                elif failure.kind == "reset":
                    linger = struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0)
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
                    self.server.reset_sockets.add(id(self.connection))
                elif failure.kind in ("502", "503"):
                    self._send(int(failure.kind), [("Connection", "close")], b"Service Unavailable")
                return
        self._send(*response)

    do_GET = do_POST = _serve


class FakePortal:
    """HTTPS portal. Use as a context manager; base_url and certs.root_pem are what a client needs.

    All clients are 127.0.0.1, so the "network address" of a request is `self.device`,
    which the test sets (default "this"). Portal sessions belong to devices, not cookies.
    """

    def __init__(
        self,
        scenario: Scenario | None = None,
        *,
        tls: str = "valid",
        accounts: dict[str, str] | None = None,
        owner: str = OWNER,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.scenario = scenario or Scenario()
        self.tls = tls
        self.accounts = dict(accounts or {TC: PASSWORD})
        self.owner = owner
        self.clock = clock
        self.device = "this"
        self.sessions: dict[str, str] = {}  # device -> account id
        self.requests: list[Request] = []
        self.violations: list[str] = []  # protocol mistakes that were refused
        self.errors: list[str] = []  # bugs inside the fake
        self.credential_posts = 0
        self.kick_posts = 0  # received
        self.kicks = 0  # performed
        self.logout_posts = 0
        self.logouts = 0
        self.survey_posts = 0  # the app must never send one
        self._http: dict[str, dict] = {}  # JSESSIONID -> {"views": {value: page}, "pending": account}
        self._release: dict[str, float] = {}
        self._failures: list[_Failure] = []
        self._lock = threading.RLock()
        self._stopping = threading.Event()
        self._server: _Server | None = None

    # -- lifecycle

    def start(self) -> "FakePortal":
        self._tmp = tempfile.TemporaryDirectory(prefix="fakeportal-")
        self.certs = Certs(self._tmp.name, self.tls)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.certs.chain_pem, self.certs.key_pem)
        self._server = _Server(_Handler, self, context)
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()
        self.host, self.port = "127.0.0.1", self._server.server_address[1]
        self.base_url = f"https://{self.host}:{self.port}"
        return self

    def stop(self) -> None:
        self._stopping.set()
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            self._tmp.cleanup()

    def __enter__(self) -> "FakePortal":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # -- test controls

    def fail(self, kind: str, n: int = 1, *, method: str | None = None, path: str | None = None,
             after: bool = False, seconds: float | None = None) -> None:
        """Queue: the next n matching requests fail. after=True processes the request first
        (state changes, answer lost). "tls_drop" applies to new connections and ignores filters."""
        if kind not in FAILURES:
            raise ValueError(f"unknown failure: {kind}")
        if seconds is None:
            seconds = 1.0 if kind == "slow" else self.scenario.hang_seconds
        with self._lock:
            self._failures.append(_Failure(kind, n, method, path, after, seconds))

    def login_device(self, device: str, account: str = TC) -> None:
        """Put `account` online on `device` without any HTTP traffic."""
        with self._lock:
            self._drop_account(account)
            self.sessions[device] = account

    def logout_device(self, device: str) -> None:
        with self._lock:
            self.sessions.pop(device, None)

    @property
    def survey_open(self) -> bool:
        return self.scenario.survey is not None and self.scenario.survey_left > 0

    def expire_views(self) -> None:
        """Forget every ViewState (server restart / view expiry)."""
        with self._lock:
            for state in self._http.values():
                state["views"].clear()

    def requests_to(self, path: str, method: str | None = None) -> list[Request]:
        return [r for r in self.requests if r.path.split("?")[0] == path and method in (None, r.method)]

    # -- internals

    def _drop_account(self, account: str) -> None:
        for device in [d for d, a in self.sessions.items() if a == account]:
            del self.sessions[device]

    def _take(self, match: Callable[[_Failure], bool]) -> _Failure | None:
        for failure in self._failures:
            if match(failure):
                failure.left -= 1
                if failure.left <= 0:
                    self._failures.remove(failure)
                return failure
        return None

    def _take_tls_drop(self) -> bool:
        with self._lock:
            return self._take(lambda f: f.kind == "tls_drop") is not None

    def _handle(self, method, target, headers, form):
        path = urlsplit(target).path.split(";")[0]
        with self._lock:
            try:
                morsel = SimpleCookie(headers.get("Cookie", "")).get("JSESSIONID")
            except CookieError:
                morsel = None
            sid = morsel.value if morsel and morsel.value in self._http else ""
            request = Request(method, target, {k.lower(): v for k, v in headers.items()}, form, self.device, sid)
            self.requests.append(request)
            if method == "POST":
                if path == CHECK:
                    self.credential_posts += 1
                elif path == LIMIT:
                    self.kick_posts += 1
                elif path == INDEX:
                    self.logout_posts += 1
                elif path == SURVEY:
                    self.survey_posts += 1
            failure = self._take(
                lambda f: f.kind != "tls_drop" and f.method in (None, method) and f.path in (None, path)
            )
            if failure and not failure.after and failure.kind != "slow":
                return failure, None
            return failure, _Exchange(self, request, path).run()


class _Exchange:
    """One request against the portal state; called with the portal lock held."""

    def __init__(self, portal: FakePortal, request: Request, path: str) -> None:
        self.p, self.r, self.path = portal, request, path
        self.s = portal.scenario
        self.sid = request.session_id
        self.cookies: list = []

    # -- plumbing

    def _new_session(self, state: dict | None = None) -> None:
        self.sid = secrets.token_hex(16).upper()
        self.p._http[self.sid] = state or {"views": {}, "pending": None}
        self.cookies = [("Set-Cookie", f"JSESSIONID={self.sid}; Path=/; Secure; HttpOnly")]

    def _rotate(self) -> None:
        """Spring session-fixation protection: a new id after authentication."""
        self._new_session(self.p._http.pop(self.sid, None))

    def _view(self, page: str) -> str:
        if not self.sid:
            self._new_session()
        value = f"{secrets.randbelow(10**18)}:-{secrets.randbelow(10**18)}"
        self.p._http[self.sid]["views"][value] = page
        return value

    def _valid_view(self, page: str) -> bool:
        state = self.p._http.get(self.sid)
        return bool(state) and state["views"].get(self.r.form.get("javax.faces.ViewState")) == page

    def _reply(self, status: int, body: str = "", content_type: str = "text/html", extra=()):
        headers = [("Content-Type", f"{content_type};charset=UTF-8"), *self.cookies, *extra]
        return status, headers, body.encode("utf-8")

    def _url(self, path: str) -> str:
        style, port = self.s.redirect_style, self.p.port
        if style == "relative":
            return path
        if style == "offhost":
            return f"https://portal.invalid{path}"
        return f"{style}://{self.p.host}:{port}{path}"

    def _redirect(self, path: str):
        return self._reply(302, extra=[("Location", self._url(path))])

    def _xml(self, body: str, status: int = 200):
        return self._reply(status, body, "text/xml")

    # -- routing

    def run(self):
        route = {
            ("GET", "/"): self.get_index,
            ("GET", INDEX): self.get_index,
            ("GET", LOGIN): self.get_login,
            ("GET", LIMIT): self.get_limit,
            ("GET", SURVEY): self.get_survey,
            ("POST", CHECK): self.post_login,
            ("POST", LIMIT): self.post_kick,
            ("POST", INDEX): self.post_logout,
        }.get((self.r.method, self.path))
        return route() if route else self._reply(404, "Not Found")

    def _survey_due(self, kind: str) -> bool:
        return self.s.survey == kind and self.p.survey_open

    def _ask_survey(self):
        return self._redirect(SURVEY) if self.s.survey_style == "redirect" else self.get_survey()

    def get_survey(self):
        if not self.p.survey_open:
            return self._redirect(INDEX)
        self.s.survey_left -= 1
        return self._reply(200, pages.survey_page(self.s.lang, self._view(SURVEY)))

    def get_index(self):
        account = self.p.sessions.get(self.r.device)
        if self._survey_due("session" if account else "login"):
            return self._ask_survey()
        if account is None and self.s.announcement:
            return self._reply(200, pages.announcement_page(self.s.lang, self._view(INDEX)))
        if account is None:
            return self._redirect(LOGIN)
        packages = self.s.packages
        if self.s.quota_missing_loads > 0:
            self.s.quota_missing_loads -= 1
            packages = None
        return self._reply(200, pages.index_page(
            self.s.lang, self._view(INDEX), owner=self.p.owner, packages=packages,
            number_format=self.s.number_format, session_time=self.s.session_time,
            remaining_time=self.s.remaining_time, logout_id=self.s.logout_button_id,
        ))

    def get_login(self):
        if self.r.device in self.p.sessions:
            return self._redirect(INDEX)
        if self._survey_due("login"):
            return self._ask_survey()
        return self._login_page(error="error" in urlsplit(self.r.path).query, captcha=self.s.captcha == "login")

    def _login_page(self, **flags):
        return self._reply(200, pages.login_page(self.s.lang, self._view(LOGIN), **flags))

    def get_limit(self):
        state = self.p._http.get(self.sid)
        if not state or not state["pending"]:
            return self._redirect(LOGIN)
        return self._reply(200, pages.limit_page(self.s.lang, self._view(LIMIT), button_id=self.s.kick_button_id))

    def post_login(self):
        form = self.r.form
        refusal = None
        if "j_username" not in form or "j_password" not in form:
            refusal = "login: not a form-encoded j_username/j_password post"
        elif self.s.require_cookie and not self.sid:
            refusal = "login: no session cookie"
        elif self.s.require_viewstate and not self._valid_view(LOGIN):
            refusal = "login: missing or stale ViewState"
        if refusal:
            self.p.violations.append(refusal)
            return self._redirect(LOGIN)
        account, password = form["j_username"], form["j_password"]
        if self.s.captcha == "result":
            return self._login_page(captcha=True)
        if self._survey_due("post") and self.p.credential_posts % self.s.survey_every == 0:
            return self._ask_survey()
        if self.p.accounts.get(account) != password:
            if self.s.wrong_password == "page":
                return self._login_page(error=True)
            return self._redirect(LOGIN + ("?error=true" if self.s.wrong_password == "redirect" else ""))
        if not self.sid:
            self._new_session()
        self._rotate()
        elsewhere = any(a == account and d != self.r.device for d, a in self.p.sessions.items())
        if elsewhere or self.p.clock() < self.p._release.get(account, float("-inf")):
            self.p._http[self.sid]["pending"] = account
            return self._redirect(LIMIT)
        self.p._drop_account(account)
        self.p.sessions[self.r.device] = account
        return self._redirect(INDEX)

    def _ajax_refusal(self, what: str, page: str, form_name: str, button: str, fields: tuple):
        """Answer the way JSF would to a broken ajax postback, or None if it is well formed."""
        if not self.s.strict:
            return None
        form = self.r.form
        if (self.r.headers.get("faces-request") != "partial/ajax"
                or form.get("javax.faces.partial.ajax") != "true"):
            self.p.violations.append(f"{what}: not a partial/ajax request")
            # full postback without the ajax markers: a plain page, nothing executed
            return self._reply(200, "<html><body></body></html>")
        if not self._valid_view(page):
            self.p.violations.append(f"{what}: missing or stale ViewState")
            return self._xml(pages.partial_error())
        expected = {"javax.faces.source": button, button: button, form_name: form_name}
        wrong = [k for k, v in expected.items() if form.get(k) != v] + [k for k in fields if not form.get(k)]
        if wrong:
            self.p.violations.append(f"{what}: missing or wrong fields {wrong}")
            # JSF does not see a submitted form/button: view re-rendered, action not run, no error
            return self._xml(pages.partial_update(self._view(page)))
        return None

    def post_kick(self):
        state = self.p._http.get(self.sid)
        if not state or not state["pending"]:
            self.p.violations.append("kick: not on the session that was shown the limit page")
            return self._xml(pages.partial_redirect(self._url(LOGIN), self.s.redirect_quote))
        refused = self._ajax_refusal(
            "kick", LIMIT, "maxForm", self.s.kick_button_id,
            ("javax.faces.partial.execute", "javax.faces.partial.render"),
        )
        if refused:
            return refused
        result = self.s.kick_result
        if result == "error":
            return self._xml(pages.partial_error())
        if result == "http500":
            return self._reply(500, "Internal Server Error")
        if result == "login_302":
            return self._redirect(LOGIN)
        if result == "login_redirect":
            return self._xml(pages.partial_redirect(self._url(LOGIN), self.s.redirect_quote))
        account = state["pending"]
        state["pending"] = None
        self.p._drop_account(account)
        if self.s.release_delay:
            self.p._release[account] = self.p.clock() + self.s.release_delay
        self.p.kicks += 1
        return self._xml(pages.partial_redirect(self._url(self.s.kick_redirect), self.s.redirect_quote))

    def post_logout(self):
        if self.r.device not in self.p.sessions:
            return self._redirect(LOGIN)
        refused = self._ajax_refusal(
            "logout", INDEX, "servisUpdateForm", self.s.logout_button_id, ("javax.faces.partial.execute",)
        )
        if refused:
            return refused
        result = self.s.logout_result
        if result == "error":
            return self._xml(pages.partial_error())
        if result == "http500":
            return self._reply(500, "Internal Server Error")
        if result != "ignored":
            del self.p.sessions[self.r.device]
            self.p.logouts += 1
        return self._xml(pages.partial_redirect(self._url(LOGIN), self.s.redirect_quote))


class _ProbeHandler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        probe = self.server.owner
        probe.paths.append(self.path)
        mode, status, body, location = probe.mode, 200, b"", None
        if mode == "hang":
            probe._stopping.wait(probe.hang_seconds)
            self.close_connection = True
            return
        if mode == "captive":
            status, location = 302, probe.redirect_to
        elif mode == "wrong_body":
            body = b"<html><body>Please sign in</body></html>"
        elif self.path == "/generate_204":
            status = 204
        elif self.path == "/connecttest.txt":
            body = b"Microsoft Connect Test"
        else:
            status = 404
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        if status != 204:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class FakeProbe:
    """Plain-HTTP connectivity endpoint: /generate_204 and /connecttest.txt.

    mode: online | captive | wrong_body | hang
    """

    def __init__(self, mode: str = "online", *, redirect_to: str = "https://127.0.0.1/login.html",
                 hang_seconds: float = 30.0) -> None:
        self.mode, self.redirect_to, self.hang_seconds = mode, redirect_to, hang_seconds
        self.paths: list[str] = []
        self.errors: list[str] = []
        self._stopping = threading.Event()

    def start(self) -> "FakeProbe":
        self._server = _Server(_ProbeHandler, self)
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        return self

    def stop(self) -> None:
        self._stopping.set()
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self) -> "FakeProbe":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
