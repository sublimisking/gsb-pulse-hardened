"""A whole fake PC around the real service: Wi-Fi, DNS, WARP, probes, clock. Nothing real is touched."""

from __future__ import annotations

from collections import deque

from pulse.portal import client as client_module
from pulse.portal.client import KickTicket, LoginResult, LogoutResult
from pulse.portal.parsing import PortalStatus, QuotaPackage
from pulse.service import Service
from tests.fakeportal import OWNER, PASSWORD, TC
from tests.portal.portal_helpers import FastClient, root_only


class Time:
    def __init__(self):
        self.now = 1_800_000_000.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Protector:
    def protect(self, text):
        return "x" + text[::-1]

    def unprotect(self, token):
        if not token.startswith("x"):
            raise OSError("broken")
        return token[:0:-1]


class Wifi:
    def __init__(self):
        self.connected, self.ssid, self.bssid, self.denied = True, "GSBWIFI", "aa:bb:cc:dd:ee:01", False
        self.aps, self.calls, self.targets = [], [], []
        self.joins = True

    def status(self):
        hidden = self.denied or not self.connected
        return {
            "connected": self.connected, "ssid": "" if hidden else self.ssid, "bssid": "" if hidden else self.bssid,
            "signal": 70, "band": "5 GHz", "rx_mbps": 100.0, "tx_mbps": 50.0, "adapter": "Kart",
            "state": "location_denied" if self.denied else "connected" if self.connected else "disconnected",
        }

    def interface_guid(self):
        return None

    def ssids(self):
        return ["GSBWIFI"]

    def scan(self, active=True):
        self.calls.append("scan")
        return {"ok": True, "aps": self.aps, "gsb_count": 0, "total_count": len(self.aps)}

    def _join(self, ssid, bssid=""):
        if self.joins:
            self.connected, self.ssid, self.bssid = True, ssid, bssid
        return {"ok": self.joins, "message": "katıldı" if self.joins else "katılamadı"}

    def connect(self, ssid="GSBWIFI", timeout=18.0, target_ssid=""):
        self.targets.append(target_ssid)
        self.calls.append(("connect", ssid))
        return self._join(ssid)

    def connect_ap(self, ssid, bssid, timeout=14.0, target_ssid=""):
        self.targets.append(target_ssid)
        self.calls.append(("connect_ap", ssid, bssid))
        return {**self._join(ssid, bssid), "exact_bssid": self.joins}


class Dns:
    def __init__(self):
        self.servers, self.calls, self.ok = [], [], True

    def status(self):
        on = bool(self.servers)
        return {
            "interface": "Wi-Fi", "mode": "static" if on else "dhcp", "servers": list(self.servers),
            "preset_id": "custom" if on else "dhcp", "custom_dns_on": on, "using_public_dns": on,
            "presets": [],
        }

    def _set(self, name, servers):
        self.calls.append(name)
        if self.ok:
            self.servers = servers
        return {"ok": self.ok, "message": "tamam" if self.ok else "UAC onaylanmadı"}

    def apply(self, primary, secondary=""):
        return self._set(("apply", primary, secondary), [s for s in (primary, secondary) if s])

    def set_automatic(self):
        return self._set("automatic", [])

    def restore(self):
        return self._set("restore", ["10.0.0.53"])

    def flush(self):
        return self._set("flush", self.servers)


class Warp:
    def __init__(self):
        self.installed, self.on, self.calls = True, False, []

    def status(self):
        state = "not_installed" if not self.installed else "connected" if self.on else "disconnected"
        return {"installed": self.installed, "state": state, "connected": self.on, "label": state}

    def connect(self, wait=6.0):
        self.calls.append("connect")
        self.on = True
        return {"ok": True, "message": "WARP açık"}

    def disconnect(self, wait=4.0):
        self.calls.append("disconnect")
        self.on = False
        return {"ok": True, "message": "WARP kapalı"}


class Probes:
    """`answer` is a function returning online / captive / offline."""

    def __init__(self, answer):
        self.answer = answer

    def check_internet(self):
        state = self.answer()
        return {
            "online": state == "online", "captive_portal": state == "captive",
            "latency_ms": 20 if state == "online" else None, "redirect_url": None,
        }

    def ping_suite(self):
        return {"results": [], "ts": 0}

    def speed_test(self):
        return {"ok": False, "message": "yok"}


class Traffic:
    def __init__(self):
        self.resets = 0

    def sample(self):
        return {
            "rx_kbps": 0.0, "tx_kbps": 0.0, "session_rx_mb": 0.0, "session_tx_mb": 0.0, "session_total_mb": 0.0,
            "spark_rx": [], "spark_tx": [],
        }

    def reset_session(self):
        self.resets += 1


class Autostart:
    def __init__(self):
        self.enabled, self.ok = False, True

    def is_enabled(self):
        return self.enabled

    def set_enabled(self, enabled):
        if self.ok:
            self.enabled = enabled
        return {"ok": self.ok, "message": "" if self.ok else "yazılamadı"}


def page(owner=OWNER, left=20000.0):
    package = QuotaPackage("Toplam", 32768.0, left, 32768.0 - left, left / 327.68, 100 - left / 327.68)
    return PortalStatus(True, True, owner_name=owner, packages=[package], fetched_at=1.0)


LOGIN_PAGE = PortalStatus(True, False, login_page=True)
UNREACHABLE = PortalStatus(False, False, error="GSB portalına erişilemiyor.")


def ticket(at):
    return KickTicket("Telefon 10.1.2.3", at, None, "", "", None)


class Client:
    """Scripted portal client. `results` are the next login results; a function is called for one."""

    def __init__(self):
        self.page, self.results, self.logouts, self.calls = LOGIN_PAGE, deque(), deque(), []
        self.last_error = ""

    def status(self, *, timeout=6.0):
        self.calls.append("status")
        return self.page() if callable(self.page) else self.page

    def _next(self, name, hooks):
        self.calls.append(name)
        hooks["on_progress"]("Deneniyor…")
        result = self.results.popleft() if self.results else LoginResult("connected", "Bağlandı", OWNER, True)
        result = result() if callable(result) else result
        if result.status == "connected":
            self.page = page(result.owner_name or OWNER)
        return result

    def login(self, creds, *, retries, peak_mode, **hooks):
        return self._next("login", hooks)

    def kick_and_login(self, creds, ticket, **hooks):
        self.calls.append(("ticket", ticket))
        return self._next("kick", hooks)

    def logout(self):
        self.calls.append("logout")
        result = self.logouts.popleft() if self.logouts else LogoutResult(True, "Oturum başarıyla sonlandırıldı.")
        if result.confirmed:
            self.page = LOGIN_PAGE
        return result

    def count(self, name):
        return self.calls.count(name)


class World:
    """The service without threads: `run(seconds)` plays the worker loop in virtual time."""

    def __init__(self, tmp_path, make_portal=None, time=None, inline=True, **ports):
        self.time = time or Time()
        self.wifi, self.dns, self.warp = Wifi(), Dns(), Warp()
        self.traffic, self.autostart = Traffic(), Autostart()
        self.client = Client()
        self.net = "auto"
        self.probes = Probes(self._internet)
        self.events, self.chains = [], []
        self.other_app = False

        def factory(chain, sleep):
            self.chains.append(chain)
            return make_portal(self) if make_portal else self.client

        virtual = {
            "clock": self.time.clock, "monotonic": self.time.clock, "sleep": self.time.sleep,
            "spawn": lambda work: work(),
        } if inline else {}
        self.service = Service(
            lambda kind, payload: self.events.append((kind, payload)), data_dir=tmp_path / "data",
            protector=Protector(), make_portal=factory, wifi=self.wifi, dns=self.dns, warp=self.warp,
            probes=self.probes, traffic=self.traffic, autostart=self.autostart, resolve=lambda: "10.0.0.1",
            other_app=lambda: self.other_app,
            benchmark=lambda: {"results": [], "fastest": None, "system_gsb_ip": ""}, **{**virtual, **ports},
        )
        self.engine = self.service._engine

    def _internet(self):
        if self.net != "auto":
            return self.net
        return "online" if self.client.page is not LOGIN_PAGE and getattr(self.client.page, "authenticated", False) \
            else "captive"

    def add(self, label="Ana", tc=TC, password=PASSWORD, active=True):
        return self.service.add_account(label, tc, password, active)["account"]["id"]

    def run(self, seconds, step=3.0):
        end = self.time.now + seconds
        while self.time.now < end:
            self.engine.step()
            self.time.now += step

    def of(self, kind):
        return [payload for name, payload in self.events if name == kind]

    @property
    def state(self):
        return self.service.get_state()

    @property
    def intent(self):
        return self.state["autopilot"]["intent"]


class DormClient(FastClient):
    """The real client; `blocked()` stands for a tunnel or resolver that hides the portal."""

    def __init__(self, portal, time, blocked):
        super().__init__(portal.base_url, (root_only(portal),), time.clock, time.sleep)
        self._blocked = blocked

    def _request(self, session, method, url, timeout, **kwargs):
        if self._blocked():
            raise client_module._NetworkError(sent=False)
        return super()._request(session, method, url, timeout, **kwargs)


def dorm(tmp_path, portal, time):
    """Real portal client against the fake portal; the internet works while this PC holds a session with quota."""
    def blocked():
        world_wifi = world.wifi
        return world.warp.on or bool(world.dns.servers) or not world_wifi.connected or world_wifi.ssid != "GSBWIFI"

    world = World(tmp_path, lambda w: DormClient(portal, time, blocked), time)

    def internet():
        if world.net != "auto":
            return world.net
        if not world.wifi.connected:
            return "offline"
        has_quota = portal.scenario.packages[-1][2] > 0
        return "online" if "this" in portal.sessions and has_quota and not portal.survey_open else "captive"

    world.probes.answer = internet
    return world
