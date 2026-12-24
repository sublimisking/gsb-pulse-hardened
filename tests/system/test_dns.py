import json
import re
import socket
import threading

import pytest

from pulse.system import dns
from pulse.system.dns import Adapter, Dns, ElevatedTimeout, UacRefused

WIFI, OTHER = "{AAAA}", "{BBBB}"


class FakeSystem:
    """Applies the built command to a dict, so the tests cover the command text as well."""

    def __init__(self, static=None, behave=None):
        self.static = {WIFI: "", OTHER: "", **(static or {})}
        self.behave = behave
        self.commands = []
        self.flushed = 0
        self.list = [
            Adapter(OTHER, 7, "Wi-Fi Direct", 71, False, False, 25),
            Adapter(WIFI, 12, "Kablosuz Ağ Bağlantısı ş", 71, True, True, 45, ("10.0.0.1",)),
        ]

    def adapters(self):
        return self.list

    def static_servers(self, guid):
        if self.static[guid] is None:
            raise PermissionError
        return self.static[guid]

    def is_admin(self):
        return False

    def flush(self):
        self.flushed += 1
        return True

    def run_elevated(self, exe, parameters, timeout):
        self.commands.append((exe, parameters))
        if isinstance(self.behave, BaseException):
            raise self.behave
        if self.behave is not None:
            return self.behave
        guid = {a.index: a.guid for a in self.list}
        for verb, index, rest in re.findall(r"ipv4 (set|add) dnsservers name=(\d+) ([^;]+);", parameters):
            address = re.search(r"address=(\S+)", rest)
            old = self.static[guid[int(index)]]
            self.static[guid[int(index)]] = (
                "" if not address else address[1] if verb == "set" else f"{old},{address[1]}")
        return 0


@pytest.fixture
def make(tmp_path):
    def build(**kwargs):
        system = FakeSystem(**kwargs)
        return Dns(tmp_path / "dns.json", lambda: WIFI.lower(), system, sleep=lambda _: None), system
    return build


def saved(tmp_path):
    path = tmp_path / "dns.json"
    return json.loads(path.read_text()) if path.exists() else {}


def test_status_shape(make):
    d, _ = make()
    assert d.status() == {
        "interface": "Kablosuz Ağ Bağlantısı ş", "mode": "dhcp", "servers": ["10.0.0.1"], "preset_id": "dhcp",
        "custom_dns_on": False, "using_public_dns": False, "is_admin": False, "presets": dns.DNS_PRESETS,
    }


@pytest.mark.parametrize("raw,preset,public", [
    ("8.8.8.8,8.8.4.4", "google", True), ("8.8.8.8 8.8.4.4", "google", True), ("192.168.1.5", "custom", False)])
def test_status_static(make, raw, preset, public):
    status = make(static={WIFI: raw})[0].status()
    assert (status["mode"], status["preset_id"], status["using_public_dns"]) == ("static", preset, public)


def test_unreadable_state_blocks_changes(make):
    d, system = make(static={WIFI: None})
    assert d.status()["mode"] == "unknown"
    assert not d.apply("1.1.1.1")["ok"] and not system.commands


def test_no_wifi_adapter(make):
    d, system = make()
    system.list = []
    assert d.status()["mode"] == "unknown"
    assert not d.apply("1.1.1.1")["ok"] and not d.restore()["ok"] and not system.commands


def test_apply_then_off_restores_previous_static(make, tmp_path):
    d, system = make(static={WIFI: "192.168.1.5,192.168.1.6"})
    assert d.apply("1.1.1.1", "1.0.0.1")["ok"]
    assert d.apply("8.8.8.8")["ok"]
    assert saved(tmp_path) == {WIFI: ["192.168.1.5", "192.168.1.6"]}
    assert d.restore()["ok"]
    assert system.static[WIFI] == "192.168.1.5,192.168.1.6" and saved(tmp_path) == {}
    assert len(system.commands) == 3 and system.flushed == 3


def test_apply_then_off_restores_dhcp(make, tmp_path):
    d, system = make()
    d.apply("1.1.1.1", "1.0.0.1")
    assert saved(tmp_path) == {WIFI: []}
    assert "kapatıldı" in d.restore()["message"]
    assert system.static[WIFI] == "" and saved(tmp_path) == {}


def test_set_automatic_ignores_saved_static(make):
    d, system = make(static={WIFI: "192.168.1.5"})
    d.apply("1.1.1.1")
    assert d.set_automatic()["ok"] and system.static[WIFI] == ""
    assert d.restore()["ok"] and system.static[WIFI] == ""


def test_no_prompt_when_nothing_changes(make):
    d, system = make(static={WIFI: "1.1.1.1"})
    assert d.apply("1.1.1.1", "1.1.1.1")["ok"] and not system.commands


def test_warp_proxy_is_never_saved_as_previous(make, tmp_path):
    d, _ = make(static={WIFI: "127.0.2.2,127.0.2.3"})
    d.apply("1.1.1.1")
    assert saved(tmp_path) == {WIFI: []}


def test_refused_prompt_is_reported_and_leaves_no_state(make, tmp_path):
    result = (d := make(behave=UacRefused())[0]).apply("1.1.1.1")
    assert result == {"ok": False, "message": "Windows izni verilmedi."}
    assert saved(tmp_path) == {} and d.status()["mode"] == "dhcp"


@pytest.mark.parametrize("behave", [0, 1, OSError()])
def test_failure_is_never_reported_as_success(make, behave):
    assert not make(behave=behave)[0].apply("1.1.1.1")["ok"]


def test_timeout_keeps_saved_state(make, tmp_path):
    assert not make(behave=ElevatedTimeout())[0].apply("1.1.1.1")["ok"]
    assert saved(tmp_path) == {WIFI: []}


def test_state_must_be_saved_before_the_first_change(tmp_path):
    (tmp_path / "file").write_text("")
    system = FakeSystem()
    d = Dns(tmp_path / "file" / "dns.json", lambda: WIFI, system)
    assert not d.apply("1.1.1.1")["ok"] and not system.commands


@pytest.mark.parametrize("primary,secondary", [
    ("", ""), ("1.1.1", ""), ("abc", ""), ("0.0.0.0", ""), ("224.0.0.1", ""), ("255.255.255.255", ""),
    ("::1", ""), ("1.1.1.1", "x"), (None, "1.1.1.1"), ("1.1.1.1; calc", "")])
def test_bad_addresses_never_prompt(make, primary, secondary):
    d, system = make()
    assert not d.apply(primary, secondary)["ok"] and not system.commands


def test_command_line_exact():
    assert dns.build_dns_parameters([(12, ["1.1.1.1", "1.0.0.1"])]) == (
        "-NoProfile -NonInteractive -Command \"$n=[Environment]::SystemDirectory+'\\netsh.exe'; "
        "& $n interface ipv4 set dnsservers name=12 source=static address=1.1.1.1 validate=no; "
        "if($LASTEXITCODE){exit 1}; "
        "& $n interface ipv4 add dnsservers name=12 address=1.0.0.1 index=2 validate=no; "
        "if($LASTEXITCODE){exit 1}; exit 0\"")
    assert "name=12 source=dhcp;" in dns.build_dns_parameters([(12, [])])


@pytest.mark.parametrize("index", ["12", "12; calc", 0, -1, True, 1.0, None, 2**32])
def test_command_rejects_hostile_index(index):
    with pytest.raises(ValueError):
        dns.build_dns_parameters([(index, ["1.1.1.1"])])


@pytest.mark.parametrize("server", [
    "1.1.1.1; calc", '1.1.1.1"', "1.1.1.1\n", " 1.1.1.1", "$(calc)", "`calc`", "1.1.1.1 & calc", "1.1.1.1'", "",
    "01.1.1.1", "１.1.1.1", "1.1.1.1/24", "::1", 16843009, b"\x01\x01\x01\x01", None])
def test_command_rejects_hostile_server(server):
    for servers in ([server], ["1.1.1.1", server]):
        with pytest.raises(ValueError):
            dns.build_dns_parameters([(12, servers)])


def test_command_rejects_plain_string_and_nothing():
    for changes in ([(12, "1.1.1.1")], []):
        with pytest.raises(ValueError):
            dns.build_dns_parameters(changes)


def test_tampered_state_file_is_ignored(make, tmp_path):
    for text in ('{"{AAAA}": ["1.1.1.1; calc"]}', "[]", "{", '{"{AAAA}": 5}'):
        (tmp_path / "dns.json").write_text(text)
        d, system = make(static={WIFI: "8.8.8.8"})
        assert d.restore()["ok"] and system.static[WIFI] == ""


def test_uninstaller_restores_all_adapters_with_one_prompt(tmp_path):
    path = tmp_path / "dns.json"
    path.write_text(json.dumps({WIFI: [], OTHER: ["9.9.9.9"], "{GONE}": []}))
    system = FakeSystem(static={WIFI: "1.1.1.1", OTHER: "1.1.1.1"})
    assert dns.restore_dns_entry(path, system) == 0
    assert (system.static[WIFI], system.static[OTHER], len(system.commands)) == ("", "9.9.9.9", 1)


def test_uninstaller_without_changes_or_with_refusal(tmp_path):
    path = tmp_path / "dns.json"
    system = FakeSystem()
    assert dns.restore_dns_entry(path, system) == 0 and not system.commands
    path.write_text(json.dumps({WIFI: []}))
    assert dns.restore_dns_entry(path, FakeSystem(static={WIFI: "1.1.1.1"}, behave=UacRefused())) == 1
    assert path.exists()


def test_wifi_adapter_choice_without_wlan_guid():
    assert dns.pick_wifi(FakeSystem().list, None).guid == WIFI
    assert dns.pick_wifi(FakeSystem().list, "{GONE}") is None


def test_flush_fallbacks(make):
    d, system = make(behave=0)
    system.flush = lambda: False
    system.ipconfig_flush = lambda: True
    assert d.flush()["ok"] and not system.commands
    system.ipconfig_flush = lambda: False
    assert d.flush()["ok"] and system.commands[0][1] == "/flushdns"
    system.behave = UacRefused()
    assert not d.flush()["ok"]


class FakeSocket:
    def __init__(self, reply):
        self.reply = reply

    def __call__(self, *_):
        return self

    __enter__ = __call__

    def __exit__(self, *_):
        pass

    def settimeout(self, _):
        pass

    def sendto(self, packet, address):
        self.packet = packet

    def recvfrom(self, _):
        if self.reply is None:
            raise socket.timeout
        return self.packet[:2] + self.reply, None


@pytest.mark.parametrize("reply,reached,resolved", [
    (b"\x81\x80\0\1\0\2\0\0\0\0", True, True), (b"\x81\x83\0\1\0\0\0\0\0\0", True, False), (b"", False, False),
    (None, False, False)])
def test_query_dns(reply, reached, resolved):
    result = dns.query_dns("1.1.1.1", "cloudflare.com", make_socket=FakeSocket(reply))
    assert (result["latency_ms"] is not None, result["resolved"]) == (reached, resolved)


def test_benchmark_shape():
    def query(server, domain):
        ok = server != "9.9.9.9"
        return {"latency_ms": {"8.8.8.8": 5}.get(server, 20) if ok else None, "resolved": ok and server == "8.8.8.8"}

    result = dns.benchmark(query, lambda: "10.1.1.1")
    assert result["fastest"] == {
        "id": "google", "name": "Google Public DNS", "primary": "8.8.8.8", "latency_ms": 5,
        "gsb_resolved": True, "gsb_resolve_ms": 5, "reachable": True}
    assert len(result["results"]) == 5 and result["system_gsb_ip"] == "10.1.1.1"
    assert dns.benchmark(lambda *_: {"latency_ms": None, "resolved": False}, lambda: "")["fastest"] is None


def test_portal_lookup_has_a_time_limit():
    release = threading.Event()
    assert dns.resolve_portal_ip(0.05, lambda _: release.wait(5) and "") == ""
    release.set()
    assert dns.resolve_portal_ip(2, lambda _: "10.0.0.9") == "10.0.0.9"


@pytest.mark.parametrize("bad", [["x"], ["0.0.0.0"], "1.1.1.1", None])
def test_n06_one_bad_entry_keeps_the_others_and_fails_the_exit_code(tmp_path, bad):
    path = tmp_path / "dns.json"
    path.write_text(json.dumps({WIFI: [], OTHER: bad}), encoding="utf-8")
    system = FakeSystem(static={WIFI: "1.1.1.1"})
    assert dns.restore_dns_entry(path, system) == 1
    assert system.static[WIFI] == ""
    assert saved(tmp_path) == {OTHER: bad}


@pytest.mark.parametrize("content", ["{broken", "[]", json.dumps({"{GONE}": ["9.9.9.9"]})])
def test_n06_nothing_restorable_is_a_failure(tmp_path, content):
    path = tmp_path / "dns.json"
    path.write_text(content, encoding="utf-8")
    assert dns.restore_dns_entry(path, FakeSystem()) == 1


def test_upgrade_preset_without_saved_state_counts_as_automatic(make, tmp_path):
    d, system = make(static={WIFI: "1.1.1.1,1.0.0.1"})
    assert d.apply("9.9.9.9", "149.112.112.112")["ok"]
    assert saved(tmp_path) == {WIFI: []}
    assert d.restore()["ok"] and system.static[WIFI] == ""


def test_upgrade_preset_with_refused_prompt_leaves_no_state(make, tmp_path):
    d, _ = make(static={WIFI: "1.1.1.1,1.0.0.1"}, behave=UacRefused())
    assert not d.apply("9.9.9.9")["ok"] and saved(tmp_path) == {}
