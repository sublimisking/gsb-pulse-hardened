import ctypes
import math
import xml.etree.ElementTree as ET
from ctypes import wintypes

import pytest

from pulse.system import wifi
from pulse.system.wifi import Bss, Connection, Interface, Wifi, WlanApi, WlanError

GUID_A = "{11111111-2222-3333-4444-555555555555}"
AP1, AP2 = "aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakeApi:
    def __init__(self, conn=None, bss=(), profiles=(), error=None, refuse=0, joins=True):
        self.conn, self.bss, self.saved = conn, list(bss), list(profiles)
        self.error, self.refuse, self.joins = error, refuse, joins
        self.state = 1 if conn else 4
        self.calls = []

    def interfaces(self):
        return [Interface(GUID_A, "Kablosuz Kart", self.state)]

    def _read(self):
        if self.error:
            raise WlanError(self.error)

    def connection(self, guid):
        self._read()
        return self.conn

    def bss_list(self, guid):
        self._read()
        return self.bss

    def auth_algorithms(self, guid):
        self._read()
        return {"GSBWIFI": 1}

    def scan(self, guid):
        self.calls.append("scan")
        self._read()

    def profiles(self, guid):
        return self.saved

    def set_profile(self, guid, xml):
        self.calls.append(("profile", xml))

    def disconnect(self, guid):
        self.calls.append("disconnect")
        self.state, self.conn = 4, None

    def connect(self, guid, profile, bssid=None):
        self.calls.append(("connect", profile, bssid))
        if self.refuse:
            code, self.refuse = self.refuse, 0
            raise WlanError(code)
        if self.joins:
            self.state, self.conn = 1, Connection(profile, profile, bssid or AP1, 70, 100.0, 50.0)


def make(**kwargs):
    api, clock = FakeApi(**kwargs), Clock()
    return Wifi(api, clock, clock.sleep), api


def home():
    return Connection("Ev", "Ev", AP2, 60, 10.0, 10.0)


def test_status_shape_and_values_without_localized_text():
    conn = Connection("GSBWIFI", "GSBWIFI", AP1, 81, 866.7, 433.3)
    w, _ = make(conn=conn, bss=[Bss("GSBWIFI", AP1, 80, 8, 5180)])
    assert w.status() == {
        "connected": True, "ssid": "GSBWIFI", "bssid": AP1, "signal": 81, "band": "5 GHz",
        "rx_mbps": 866.7, "tx_mbps": 433.3, "adapter": "Kablosuz Kart", "state": "connected",
    }


def test_missing_location_permission_is_a_distinct_state():
    w, _ = make(conn=home(), error=5)
    status = w.status()
    assert (status["connected"], status["ssid"], status["state"]) == (True, "", "location_denied")
    for active in (True, False):
        scan = w.scan(active)
        assert scan == {
            "ok": False, "error": wifi.LOCATION_HINT, "aps": [], "gsb_count": 0, "current_bssid": "",
        }


def test_disconnected_and_no_interface():
    w, api = make()
    assert w.status()["state"] == "disconnected"
    api.interfaces = lambda: []
    assert w.status()["connected"] is False
    assert w.scan()["ok"] is False
    assert w.interface_guid() is None


# Expected scores worked out by hand from the old formula, e.g. first row: 80*0.72 + 22 + 9 + 8 + 6 = 102.6 -> 100.
@pytest.mark.parametrize("signal,band,radio,stations,util,score,reasons", [
    (80, "5 GHz", "802.11ax", 2, 10, 100, ["Çok yakın", "5 GHz hızlı bant", "Wi-Fi 6"]),
    (60, "2.4 GHz", "802.11n", 20, 70, 7, ["İyi sinyal", "2.4 GHz", "Kalabalık (20 cihaz)"]),
    (40, "5 GHz", "802.11ac", 5, None, 43, ["5 GHz (uzak)", "Wi-Fi 5", "5 cihaz"]),
    (30, "2.4 GHz", "802.11g", None, None, 22, ["Zayıf sinyal", "2.4 GHz"]),
    (10, "2.4 GHz", "802.11g", 30, 100, 1, ["Zayıf sinyal", "2.4 GHz", "Kalabalık (30 cihaz)"]),
    (45, "6 GHz", "802.11ax", None, 45, 56, ["5 GHz hızlı bant", "Wi-Fi 6", "Kanal %45 dolu"]),
])
def test_score_matches_old_formula(signal, band, radio, stations, util, score, reasons):
    ap = dict(signal=signal, band=band, radio_type=radio, connected_stations=stations, channel_util_pct=util)
    assert wifi.score_ap(ap) == (score, reasons)


@pytest.mark.parametrize("signal,radius", [(100, 0.18), (56, 0.55), (12, 0.92), (0, 0.92)])
def test_radar_matches_old_formula(signal, radius):
    # sha256("aa:bb:cc:dd:ee:01") starts with 077a
    angle = 0x077a / 65535 * 2 * math.pi
    assert wifi.radar_coords(AP1.upper(), signal) == (
        round(radius * math.cos(angle), 3), round(radius * math.sin(angle), 3))


def test_scan_ranks_gsb_first_and_keeps_shape():
    load = bytes([0, 1, 65, 11, 5, 4, 0, 128, 0, 0])
    w, api = make(conn=home(), bss=[
        Bss("Ev", AP2, 99, 10, 5180), Bss("GSBWIFI", AP1, 50, 7, 2437, load),
        Bss("GSBWIFI", AP1, 50, 7, 2437, load), Bss("", "aa:bb:cc:dd:ee:03", 20, 10, 5975),
    ])
    result = w.scan()
    assert "scan" in api.calls
    assert (result["total_count"], result["gsb_count"], result["current_ssid"]) == (3, 1, "Ev")
    first, second, hidden = result["aps"]
    assert result["best_gsb"] is first and first["recommended"] and not second["recommended"]
    assert set(first) == {
        "ssid", "auth", "bssid", "signal", "radio_type", "band", "channel", "connected_stations",
        "channel_util_pct", "recommended", "score", "reasons", "radar_x", "radar_y", "is_current", "is_gsb", "is_5ghz",
    }
    assert (first["auth"], first["channel"], first["connected_stations"], first["channel_util_pct"]) == ("Open", 6, 4, 50)
    assert second["is_current"] and (hidden["ssid"], hidden["band"], hidden["channel"]) == ("(Gizli Ağ)", "6 GHz", 5)


def test_passive_scan_does_not_trigger_a_scan():
    w, api = make(conn=home())
    assert w.scan(active=False)["ok"] and api.calls == []


def test_truncated_information_elements():
    assert wifi.bss_load(bytes([11, 5, 1])) == (None, None)
    assert wifi.bss_load(b"\x0b") == (None, None)


def test_profile_xml_escapes_ssid():
    name = 'gsb<&"x>'
    root = ET.fromstring(wifi.build_open_profile(name))
    ns = {"w": "http://www.microsoft.com/networking/WLAN/profile/v1"}
    assert root.find("w:name", ns).text == name
    assert root.find("w:SSIDConfig/w:SSID/w:hex", ns).text == name.encode().hex().upper()
    assert root.find("w:connectionMode", ns).text == "auto"
    with pytest.raises(ValueError):
        wifi.build_open_profile("ş" * 17)


def test_connect_creates_profile_only_for_gsb_networks():
    w, api = make()
    assert w.connect("GSBWIFI") == {"ok": True, "message": "GSBWIFI ağına bağlanıldı."}
    assert api.calls[0][0] == "profile"
    w, api = make()
    assert not w.connect("Kafe")["ok"] and api.calls == []


def test_connect_when_already_there_does_nothing():
    w, api = make(conn=Connection("GSBWIFI", "GSBWIFI", AP1, 1, 1, 1))
    assert w.connect("gsbwifi")["ok"] and api.calls == []


def test_connect_ap_exact_and_other():
    w, api = make(conn=home(), profiles=["GSBWIFI"])
    result = w.connect_ap("GSBWIFI", AP1.upper().replace(":", "-"))
    assert result["ok"] and result["exact_bssid"]
    assert api.calls == ["disconnect", ("connect", "GSBWIFI", AP1)]

    w, api = make(profiles=["GSBWIFI"])
    real = api.connect
    api.connect = lambda guid, profile, bssid=None: real(guid, profile, AP2)
    result = w.connect_ap("GSBWIFI", AP1)
    assert result["ok"] and not result["exact_bssid"] and AP2 in result["message"]


def test_refused_ap_connection_returns_to_previous_network():
    w, api = make(conn=home(), profiles=["GSBWIFI"], refuse=87)
    result = w.connect_ap("GSBWIFI", AP1)
    assert not result["ok"] and "Önceki ağa" in result["message"]
    assert api.calls[-1] == ("connect", "Ev", None)


def test_ap_timeout_returns_to_previous_network():
    w, api = make(conn=home(), profiles=["GSBWIFI"], joins=False)
    assert not w.connect_ap("GSBWIFI", AP1)["ok"]
    assert api.calls[-1] == ("connect", "Ev", None)


def test_no_disconnect_without_a_known_way_back():
    w, api = make(conn=home(), profiles=["GSBWIFI"], error=5)
    result = w.connect_ap("GSBWIFI", AP1)
    assert "disconnect" not in api.calls
    assert result["ok"] and not result["exact_bssid"] and "doğrulanamadı" in result["message"]


@pytest.mark.parametrize("bad", ["", "zz:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee", "aa:bb:cc:dd:ee:01:02", None, "1:2:3:4:5:6"])
def test_bad_bssid(bad):
    w, api = make()
    assert not w.connect_ap("GSBWIFI", bad)["ok"] and api.calls == []


class FakeDll:
    """Fills caller pointers the way wlanapi.dll does and counts what is released."""

    def __init__(self, fail=None):
        self.opened = self.closed = 0
        self.live, self.buffers = set(), []

        def out(pointer, buffer):
            self.buffers.append(buffer)
            pointer._obj.value = ctypes.addressof(buffer)
            self.live.add(ctypes.addressof(buffer))
            return 0

        class Function:
            def __init__(self, name, body):
                self.name, self.body = name, body

            def __call__(self, *args):
                return 5 if self.name == fail else self.body(*args)

        def opening(*_):
            self.opened += 1
            return 0

        def closing(*_):
            self.closed += 1
            return 0

        def listing(entries, first=None):
            entry = type(entries[0])
            header = type("L", (ctypes.Structure,), {
                "_fields_": [("a", wintypes.DWORD), ("b", wintypes.DWORD), ("items", entry * len(entries)),
                             ("tail", ctypes.c_ubyte * 16)]})
            value = header(items=(entry * len(entries))(*entries))
            value.a, value.b = (len(entries), 0) if first is None else (ctypes.sizeof(header), len(entries))
            return value

        iface = wifi.WLAN_INTERFACE_INFO(wifi._guid(GUID_A), "Kart ığüş", 1)
        attributes = wifi.WLAN_CONNECTION_ATTRIBUTES(strProfileName="P", wlanSignalQuality=70, ulRxRate=97500)
        entry = wifi.WLAN_BSS_ENTRY(uLinkQuality=66, dot11BssPhyType=10, ulChCenterFrequency=5180000)
        for target in (attributes.dot11Ssid, entry.dot11Ssid):
            target.uSSIDLength = 3
            target.ucSSID[:3] = b"abc"
        entry.ulIeOffset, entry.ulIeSize = ctypes.sizeof(entry), 5
        broken = wifi.WLAN_BSS_ENTRY(ulIeOffset=5000, ulIeSize=5000)

        def bss(*args):
            value = listing([entry, broken], first="size")
            value.items[0].ulIeOffset = 2 * ctypes.sizeof(entry)
            value.tail[:5] = bytes([11, 3, 9, 0, 255])
            return out(args[-1], value)

        bodies = {
            "WlanOpenHandle": opening,
            "WlanCloseHandle": closing,
            "WlanFreeMemory": lambda p: self.live.remove(p.value),
            "WlanEnumInterfaces": lambda h, r, p: out(p, listing([iface])),
            "WlanQueryInterface": lambda *a: out(a[5], attributes),
            "WlanGetNetworkBssList": bss,
            "WlanGetAvailableNetworkList": lambda *a: out(a[-1], listing(
                [wifi.WLAN_AVAILABLE_NETWORK(dot11Ssid=entry.dot11Ssid, dot11DefaultAuthAlgorithm=7)])),
            "WlanGetProfileList": lambda *a: out(a[-1], listing([wifi.WLAN_PROFILE_INFO("Ev Ağı", 0)])),
        }
        for name in wifi._PROTOTYPES:
            setattr(self, name, Function(name, bodies.get(name, lambda *a: 0)))


def test_api_reads_structures_and_frees_everything():
    dll = FakeDll()
    api = WlanApi(dll)
    assert api.interfaces() == [Interface(GUID_A, "Kart ığüş", 1)]
    assert api.connection(GUID_A) == Connection("P", "abc", "00:00:00:00:00:00", 70, 97.5, 0.0)
    good, broken = api.bss_list(GUID_A)
    assert (good.ssid, good.signal, good.freq_mhz, wifi.bss_load(good.ies)) == ("abc", 66, 5180, (9, 100))
    assert broken.ies == b""
    assert api.auth_algorithms(GUID_A) == {"abc": 7}
    assert api.profiles(GUID_A) == ["Ev Ağı"]
    assert dll.opened == dll.closed == 5 and not dll.live


@pytest.mark.parametrize("name,call", [
    ("WlanEnumInterfaces", lambda a: a.interfaces()),
    ("WlanQueryInterface", lambda a: a.connection(GUID_A)),
    ("WlanGetNetworkBssList", lambda a: a.bss_list(GUID_A)),
    ("WlanScan", lambda a: a.scan(GUID_A)),
])
def test_api_closes_handle_on_error(name, call):
    dll = FakeDll(fail=name)
    with pytest.raises(WlanError) as caught:
        call(WlanApi(dll))
    assert caught.value.code == 5 and dll.opened == dll.closed == 1 and not dll.live


def test_api_connect_passes_profile_and_bssid():
    dll, seen = FakeDll(), {}

    def connect(handle, guid, params, reserved):
        p = params._obj
        wanted = p.pDesiredBssidList.contents
        seen.update(profile=p.strProfile, mac=bytes(wanted.BSSIDs[0]), size=wanted.Size, count=wanted.uNumOfEntries)
        return 0

    dll.WlanConnect.body = connect
    WlanApi(dll).connect(GUID_A, "GSBWIFI", AP1)
    assert seen == {"profile": "GSBWIFI", "mac": bytes.fromhex("aabbccddee01"), "size": 20, "count": 1}


@pytest.mark.parametrize("target, made", [("YurtNet", True), ("yurtnet", True), ("", False), ("Other", False)])
def test_f097_open_profile_for_the_configured_target(target, made):
    created = []
    api = type("Api", (), {"profiles": lambda self, g: [], "set_profile": lambda self, g, xml: created.append(xml)})()
    wifi = Wifi.__new__(Wifi)
    wifi._api = api
    assert (wifi._profile_for("g", "YurtNet", target) == "YurtNet") is made
    assert len(created) == made
