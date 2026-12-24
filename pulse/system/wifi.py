"""Wi-Fi status, access-point scan and connect through the Windows WLAN API (no localized text)."""

from __future__ import annotations

import ctypes
import hashlib
import math
import re
import time
import uuid
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, Callable, Iterator

ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183
ERROR_SERVICE_NOT_ACTIVE = 1062

STATE_CONNECTED = 1
STATE_NAMES = {
    0: "not ready",
    1: "connected",
    2: "ad hoc",
    3: "disconnecting",
    4: "disconnected",
    5: "associating",
    6: "discovering",
    7: "authenticating",
}
LOCATION_DENIED = "location_denied"
LOCATION_HINT = (
    "Windows konum izni kapalı olduğu için Wi-Fi bilgileri okunamıyor. Ayarlar > Gizlilik ve güvenlik > "
    "Konum bölümünden konum hizmetlerini ve masaüstü uygulamalarının konum erişimini açın."
)

PHY_NAMES = {
    4: "802.11a", 5: "802.11b", 6: "802.11g", 7: "802.11n",
    8: "802.11ac", 9: "802.11ad", 10: "802.11ax", 11: "802.11be",
}
AUTH_NAMES = {
    1: "Open", 2: "Shared", 3: "WPA-Enterprise", 4: "WPA-Personal", 5: "WPA-None",
    6: "WPA2-Enterprise", 7: "WPA2-Personal", 8: "WPA3-Enterprise 192-bit",
    9: "WPA3-Personal", 10: "OWE", 11: "WPA3-Enterprise",
}


class WlanError(OSError):
    def __init__(self, code: int) -> None:
        super().__init__(f"WLAN API hatası {code}")
        self.code = code


@dataclass(frozen=True)
class Interface:
    guid: str
    description: str
    state: int


@dataclass(frozen=True)
class Connection:
    profile: str
    ssid: str
    bssid: str
    signal: int
    rx_mbps: float
    tx_mbps: float


@dataclass(frozen=True)
class Bss:
    ssid: str
    bssid: str
    signal: int
    phy: int
    freq_mhz: int
    ies: bytes = b""


# -- WLAN API structures ------------------------------------------------------


class GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]


class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", GUID),
        ("strInterfaceDescription", wintypes.WCHAR * 256),
        ("isState", wintypes.DWORD),
    ]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [("uSSIDLength", wintypes.ULONG), ("ucSSID", ctypes.c_ubyte * 32)]


class WLAN_CONNECTION_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("isState", wintypes.DWORD),
        ("wlanConnectionMode", wintypes.DWORD),
        ("strProfileName", wintypes.WCHAR * 256),
        ("dot11Ssid", DOT11_SSID),
        ("dot11BssType", wintypes.DWORD),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11PhyType", wintypes.DWORD),
        ("uDot11PhyIndex", wintypes.ULONG),
        ("wlanSignalQuality", wintypes.ULONG),
        ("ulRxRate", wintypes.ULONG),
        ("ulTxRate", wintypes.ULONG),
        ("bSecurityEnabled", wintypes.BOOL),
        ("bOneXEnabled", wintypes.BOOL),
        ("dot11AuthAlgorithm", wintypes.DWORD),
        ("dot11CipherAlgorithm", wintypes.DWORD),
    ]


class WLAN_BSS_ENTRY(ctypes.Structure):
    _fields_ = [
        ("dot11Ssid", DOT11_SSID),
        ("uPhyId", wintypes.ULONG),
        ("dot11Bssid", ctypes.c_ubyte * 6),
        ("dot11BssType", wintypes.DWORD),
        ("dot11BssPhyType", wintypes.DWORD),
        ("lRssi", wintypes.LONG),
        ("uLinkQuality", wintypes.ULONG),
        ("bInRegDomain", ctypes.c_ubyte),
        ("usBeaconPeriod", wintypes.USHORT),
        ("ullTimestamp", ctypes.c_ulonglong),
        ("ullHostTimestamp", ctypes.c_ulonglong),
        ("usCapabilityInformation", wintypes.USHORT),
        ("ulChCenterFrequency", wintypes.ULONG),
        ("uRateSetLength", wintypes.ULONG),
        ("usRateSet", wintypes.USHORT * 126),
        ("ulIeOffset", wintypes.ULONG),
        ("ulIeSize", wintypes.ULONG),
    ]


class WLAN_AVAILABLE_NETWORK(ctypes.Structure):
    _fields_ = [
        ("strProfileName", wintypes.WCHAR * 256),
        ("dot11Ssid", DOT11_SSID),
        ("dot11BssType", wintypes.DWORD),
        ("uNumberOfBssids", wintypes.ULONG),
        ("bNetworkConnectable", wintypes.BOOL),
        ("wlanNotConnectableReason", wintypes.DWORD),
        ("uNumberOfPhyTypes", wintypes.ULONG),
        ("dot11PhyTypes", wintypes.DWORD * 8),
        ("bMorePhyTypes", wintypes.BOOL),
        ("wlanSignalQuality", wintypes.ULONG),
        ("bSecurityEnabled", wintypes.BOOL),
        ("dot11DefaultAuthAlgorithm", wintypes.DWORD),
        ("dot11DefaultCipherAlgorithm", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("dwReserved", wintypes.DWORD),
    ]


class WLAN_PROFILE_INFO(ctypes.Structure):
    _fields_ = [("strProfileName", wintypes.WCHAR * 256), ("dwFlags", wintypes.DWORD)]


class DOT11_BSSID_LIST(ctypes.Structure):
    _fields_ = [
        ("Type", ctypes.c_ubyte),
        ("Revision", ctypes.c_ubyte),
        ("Size", wintypes.USHORT),
        ("uNumOfEntries", wintypes.ULONG),
        ("uTotalNumOfEntries", wintypes.ULONG),
        ("BSSIDs", (ctypes.c_ubyte * 6) * 1),
    ]


class WLAN_CONNECTION_PARAMETERS(ctypes.Structure):
    _fields_ = [
        ("wlanConnectionMode", wintypes.DWORD),
        ("strProfile", wintypes.LPCWSTR),
        ("pDot11Ssid", ctypes.POINTER(DOT11_SSID)),
        ("pDesiredBssidList", ctypes.POINTER(DOT11_BSSID_LIST)),
        ("dot11BssType", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
    ]


_PGUID = ctypes.POINTER(GUID)
_PPVOID = ctypes.POINTER(ctypes.c_void_p)
_PDWORD = ctypes.POINTER(wintypes.DWORD)
_PROTOTYPES: dict[str, tuple[Any, list[Any]]] = {
    "WlanOpenHandle": (wintypes.DWORD, [wintypes.DWORD, ctypes.c_void_p, _PDWORD, ctypes.POINTER(wintypes.HANDLE)]),
    "WlanCloseHandle": (wintypes.DWORD, [wintypes.HANDLE, ctypes.c_void_p]),
    "WlanFreeMemory": (None, [ctypes.c_void_p]),
    "WlanEnumInterfaces": (wintypes.DWORD, [wintypes.HANDLE, ctypes.c_void_p, _PPVOID]),
    "WlanQueryInterface": (
        wintypes.DWORD,
        [wintypes.HANDLE, _PGUID, ctypes.c_int, ctypes.c_void_p, _PDWORD, _PPVOID, _PDWORD],
    ),
    "WlanGetNetworkBssList": (
        wintypes.DWORD,
        [wintypes.HANDLE, _PGUID, ctypes.POINTER(DOT11_SSID), ctypes.c_int, wintypes.BOOL, ctypes.c_void_p, _PPVOID],
    ),
    "WlanGetAvailableNetworkList": (
        wintypes.DWORD, [wintypes.HANDLE, _PGUID, wintypes.DWORD, ctypes.c_void_p, _PPVOID],
    ),
    "WlanGetProfileList": (wintypes.DWORD, [wintypes.HANDLE, _PGUID, ctypes.c_void_p, _PPVOID]),
    "WlanScan": (
        wintypes.DWORD, [wintypes.HANDLE, _PGUID, ctypes.POINTER(DOT11_SSID), ctypes.c_void_p, ctypes.c_void_p],
    ),
    "WlanSetProfile": (
        wintypes.DWORD,
        [wintypes.HANDLE, _PGUID, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.BOOL,
         ctypes.c_void_p, _PDWORD],
    ),
    "WlanConnect": (
        wintypes.DWORD,
        [wintypes.HANDLE, _PGUID, ctypes.POINTER(WLAN_CONNECTION_PARAMETERS), ctypes.c_void_p],
    ),
    "WlanDisconnect": (wintypes.DWORD, [wintypes.HANDLE, _PGUID, ctypes.c_void_p]),
}

_OPCODE_CURRENT_CONNECTION = 7
_BSS_TYPE_INFRASTRUCTURE = 1
_BSS_TYPE_ANY = 3
_PROFILE_USER = 2
_LIST_HEADER = 8


def _check(code: int) -> None:
    if code:
        raise WlanError(code)


def _guid(text: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def _mac(raw: Any) -> str:
    return ":".join(f"{b:02x}" for b in raw)


def _ssid(raw: DOT11_SSID) -> str:
    return bytes(raw.ucSSID[: min(raw.uSSIDLength, 32)]).decode("utf-8", "replace").strip("\0")


class WlanApi:
    """Thin port over wlanapi.dll. Returns plain Python values; every handle and buffer is released."""

    def __init__(self, dll: Any = None) -> None:
        self._dll = dll
        self._ready = False

    def _lib(self) -> Any:
        if not self._ready:
            dll = self._dll or ctypes.WinDLL("wlanapi.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
            for name, (restype, argtypes) in _PROTOTYPES.items():
                fn = getattr(dll, name)
                fn.restype, fn.argtypes = restype, argtypes
            self._dll, self._ready = dll, True
        return self._dll

    @contextmanager
    def _handle(self) -> Iterator[tuple[Any, wintypes.HANDLE]]:
        lib = self._lib()
        handle, version = wintypes.HANDLE(), wintypes.DWORD()
        _check(lib.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(handle)))
        try:
            yield lib, handle
        finally:
            lib.WlanCloseHandle(handle, None)

    @contextmanager
    def _buffer(self, lib: Any, call: Callable[[Any], int]) -> Iterator[int]:
        ptr = ctypes.c_void_p()
        _check(call(ctypes.byref(ptr)))
        try:
            yield ptr.value or 0
        finally:
            lib.WlanFreeMemory(ptr)

    @staticmethod
    def _items(address: int, entry: Any, count_offset: int = 0) -> Any:
        if not address:
            return []
        count = wintypes.DWORD.from_address(address + count_offset).value
        return (entry * count).from_address(address + _LIST_HEADER)

    def interfaces(self) -> list[Interface]:
        with self._handle() as (lib, h), self._buffer(lib, lambda out: lib.WlanEnumInterfaces(h, None, out)) as buf:
            return [
                Interface(
                    "{" + str(uuid.UUID(bytes_le=bytes(i.InterfaceGuid.raw))).upper() + "}",
                    i.strInterfaceDescription,
                    i.isState,
                )
                for i in self._items(buf, WLAN_INTERFACE_INFO)
            ]

    def connection(self, guid: str) -> Connection:
        size = wintypes.DWORD()
        with self._handle() as (lib, h), self._buffer(
            lib,
            lambda out: lib.WlanQueryInterface(
                h, ctypes.byref(_guid(guid)), _OPCODE_CURRENT_CONNECTION, None, ctypes.byref(size), out, None
            ),
        ) as buf:
            a = WLAN_CONNECTION_ATTRIBUTES.from_address(buf)
            return Connection(
                a.strProfileName, _ssid(a.dot11Ssid), _mac(a.dot11Bssid),
                a.wlanSignalQuality, a.ulRxRate / 1000.0, a.ulTxRate / 1000.0,
            )

    def bss_list(self, guid: str) -> list[Bss]:
        with self._handle() as (lib, h), self._buffer(
            lib,
            lambda out: lib.WlanGetNetworkBssList(h, ctypes.byref(_guid(guid)), None, _BSS_TYPE_ANY, False, None, out),
        ) as buf:
            total = wintypes.DWORD.from_address(buf).value if buf else 0
            found = []
            for e in self._items(buf, WLAN_BSS_ENTRY, count_offset=4):
                start = ctypes.addressof(e) + e.ulIeOffset
                fits = start - buf + e.ulIeSize <= total
                found.append(Bss(
                    _ssid(e.dot11Ssid), _mac(e.dot11Bssid), e.uLinkQuality, e.dot11BssPhyType,
                    e.ulChCenterFrequency // 1000, ctypes.string_at(start, e.ulIeSize) if fits else b"",
                ))
            return found

    def auth_algorithms(self, guid: str) -> dict[str, int]:
        with self._handle() as (lib, h), self._buffer(
            lib, lambda out: lib.WlanGetAvailableNetworkList(h, ctypes.byref(_guid(guid)), 0, None, out)
        ) as buf:
            return {_ssid(n.dot11Ssid): n.dot11DefaultAuthAlgorithm for n in self._items(buf, WLAN_AVAILABLE_NETWORK)}

    def profiles(self, guid: str) -> list[str]:
        with self._handle() as (lib, h), self._buffer(
            lib, lambda out: lib.WlanGetProfileList(h, ctypes.byref(_guid(guid)), None, out)
        ) as buf:
            return [p.strProfileName for p in self._items(buf, WLAN_PROFILE_INFO)]

    def scan(self, guid: str) -> None:
        with self._handle() as (lib, h):
            _check(lib.WlanScan(h, ctypes.byref(_guid(guid)), None, None, None))

    def set_profile(self, guid: str, xml: str) -> None:
        reason = wintypes.DWORD()
        with self._handle() as (lib, h):
            code = lib.WlanSetProfile(
                h, ctypes.byref(_guid(guid)), _PROFILE_USER, xml, None, False, None, ctypes.byref(reason)
            )
            if code != ERROR_ALREADY_EXISTS:
                _check(code)

    def connect(self, guid: str, profile: str, bssid: str | None = None) -> None:
        params = WLAN_CONNECTION_PARAMETERS()
        params.strProfile = profile
        params.dot11BssType = _BSS_TYPE_INFRASTRUCTURE
        if bssid:
            wanted = DOT11_BSSID_LIST(0x80, 1, ctypes.sizeof(DOT11_BSSID_LIST), 1, 1)
            wanted.BSSIDs[0][:] = bytes.fromhex(bssid.replace(":", ""))
            params.pDesiredBssidList = ctypes.pointer(wanted)
        with self._handle() as (lib, h):
            _check(lib.WlanConnect(h, ctypes.byref(_guid(guid)), ctypes.byref(params), None))

    def disconnect(self, guid: str) -> None:
        with self._handle() as (lib, h):
            _check(lib.WlanDisconnect(h, ctypes.byref(_guid(guid)), None))


# -- Pure helpers -------------------------------------------------------------


def is_gsb_ssid(ssid: str) -> bool:
    return any(token in ssid.lower() for token in ("gsb", "kyk"))


def normalize_bssid(bssid: str) -> str | None:
    text = (bssid or "").strip().lower().replace("-", ":")
    return text if re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", text) else None


def band_and_channel(freq_mhz: int) -> tuple[str, int]:
    if freq_mhz >= 5925:
        return "6 GHz", 2 if freq_mhz == 5935 else (freq_mhz - 5950) // 5
    if freq_mhz >= 4900:
        return "5 GHz", (freq_mhz - 5000) // 5
    if freq_mhz == 2484:
        return "2.4 GHz", 14
    if freq_mhz >= 2400:
        return "2.4 GHz", (freq_mhz - 2407) // 5
    return "", 0


def bss_load(ies: bytes) -> tuple[int | None, int | None]:
    """Station count and channel use in percent from the BSS Load element (id 11)."""
    pos = 0
    while pos + 2 <= len(ies):
        element, length = ies[pos], ies[pos + 1]
        body = ies[pos + 2: pos + 2 + length]
        if element == 11 and len(body) >= 3:
            return int.from_bytes(body[:2], "little"), body[2] * 100 // 255
        pos += 2 + length
    return None, None


def build_open_profile(ssid: str) -> str:
    """Open, auto-connect profile. The XML library escapes the name; the hex form carries the exact SSID."""
    raw = ssid.encode("utf-8")
    if not 1 <= len(raw) <= 32:
        raise ValueError("SSID 1-32 bayt olmalı")
    root = ET.Element("WLANProfile", xmlns="http://www.microsoft.com/networking/WLAN/profile/v1")
    ET.SubElement(root, "name").text = ssid
    config = ET.SubElement(root, "SSIDConfig")
    node = ET.SubElement(config, "SSID")
    ET.SubElement(node, "hex").text = raw.hex().upper()
    ET.SubElement(node, "name").text = ssid
    ET.SubElement(config, "nonBroadcast").text = "false"
    ET.SubElement(root, "connectionType").text = "ESS"
    ET.SubElement(root, "connectionMode").text = "auto"
    security = ET.SubElement(ET.SubElement(root, "MSM"), "security")
    auth = ET.SubElement(security, "authEncryption")
    ET.SubElement(auth, "authentication").text = "open"
    ET.SubElement(auth, "encryption").text = "none"
    ET.SubElement(auth, "useOneX").text = "false"
    return ET.tostring(root, encoding="unicode")


def score_ap(ap: dict[str, Any]) -> tuple[int, list[str]]:
    sig = int(ap.get("signal") or 0)
    band = (ap.get("band") or "").lower()
    radio = (ap.get("radio_type") or "").lower()
    stations = ap.get("connected_stations")
    util = ap.get("channel_util_pct")

    score = sig * 0.72
    reasons: list[str] = []
    if "5" in band or "6" in band:
        if sig >= 45:
            score += 22.0
            reasons.append("5 GHz hızlı bant")
        else:
            score += 8.0
            reasons.append("5 GHz (uzak)")
    else:
        reasons.append("2.4 GHz")

    if "ax" in radio:
        score += 9.0
        reasons.append("Wi-Fi 6")
    elif "ac" in radio:
        score += 6.0
        reasons.append("Wi-Fi 5")
    elif "n" in radio:
        score += 3.0

    if stations is not None:
        if stations <= 3:
            score += 8.0
            reasons.append(f"Az yoğun ({stations} cihaz)")
        elif stations >= 12:
            score -= min(22.0, (stations - 8) * 1.6)
            reasons.append(f"Kalabalık ({stations} cihaz)")
        else:
            reasons.append(f"{stations} cihaz")

    if util is not None:
        if util <= 15:
            score += 6.0
        elif util >= 45:
            score -= min(24.0, (util - 30) * 0.5)
            reasons.append(f"Kanal %{util} dolu")

    if sig >= 75:
        reasons.insert(0, "Çok yakın")
    elif sig >= 55:
        reasons.insert(0, "İyi sinyal")
    elif sig < 35:
        reasons.insert(0, "Zayıf sinyal")

    return max(1, min(100, int(round(score)))), reasons[:3]


def radar_coords(bssid: str, signal: int) -> tuple[float, float]:
    digest = hashlib.sha256(bssid.lower().encode("ascii")).digest()
    angle = (int.from_bytes(digest[:2], "big") / 65535.0) * 2.0 * math.pi
    radius = 0.92 - ((max(12, min(100, signal)) - 12) / 88.0) * 0.74
    return round(radius * math.cos(angle), 3), round(radius * math.sin(angle), 3)


def rank_access_points(entries: list[Bss], auth: dict[str, int], current_bssid: str = "") -> list[dict[str, Any]]:
    aps: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for bss in entries:
        if (bss.ssid, bss.bssid) in seen:
            continue
        seen.add((bss.ssid, bss.bssid))
        band, channel = band_and_channel(bss.freq_mhz)
        stations, util = bss_load(bss.ies)
        ap: dict[str, Any] = {
            "ssid": bss.ssid or "(Gizli Ağ)",
            "auth": AUTH_NAMES.get(auth.get(bss.ssid, 0), ""),
            "bssid": bss.bssid,
            "signal": bss.signal,
            "radio_type": PHY_NAMES.get(bss.phy, ""),
            "band": band,
            "channel": channel,
            "connected_stations": stations,
            "channel_util_pct": util,
            "recommended": False,
        }
        ap["score"], ap["reasons"] = score_ap(ap)
        ap["radar_x"], ap["radar_y"] = radar_coords(bss.bssid, bss.signal)
        ap["is_current"] = bool(current_bssid) and bss.bssid == current_bssid
        ap["is_gsb"] = is_gsb_ssid(ap["ssid"])
        ap["is_5ghz"] = "5" in band or "6" in band
        aps.append(ap)
    aps.sort(key=lambda a: (a["is_gsb"], a["score"], a["signal"]), reverse=True)
    # GSB networks sort first, so the head is the best GSB AP, or the best overall if there is none.
    if aps:
        aps[0]["recommended"] = True
    return aps


def _error_text(exc: OSError) -> str:
    code = getattr(exc, "code", None)
    if code == ERROR_ACCESS_DENIED:
        return LOCATION_HINT
    if code == ERROR_SERVICE_NOT_ACTIVE:
        return "Windows WLAN hizmeti çalışmıyor."
    return f"Windows WLAN hatası (kod={code})." if code else "Windows WLAN API kullanılamıyor."


# -- Public class -------------------------------------------------------------


class Wifi:
    def __init__(
        self,
        api: Any = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api = api or WlanApi()
        self._clock = clock
        self._sleep = sleep

    def _interface(self) -> Interface | None:
        found = self._api.interfaces()
        return next((i for i in found if i.state == STATE_CONNECTED), found[0] if found else None)

    def interface_guid(self) -> str | None:
        """GUID of the active Wi-Fi adapter, for the DNS and traffic modules."""
        try:
            iface = self._interface()
        except OSError:
            return None
        return iface.guid if iface else None

    def status(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "connected": False, "ssid": "", "bssid": "", "signal": 0, "band": "",
            "rx_mbps": 0.0, "tx_mbps": 0.0, "adapter": "", "state": "disconnected",
        }
        try:
            iface = self._interface()
        except OSError as exc:
            if getattr(exc, "code", None) == ERROR_ACCESS_DENIED:
                info["state"] = LOCATION_DENIED
            return info
        if iface is None:
            return info
        info["adapter"] = iface.description
        info["state"] = STATE_NAMES.get(iface.state, "disconnected")
        if iface.state != STATE_CONNECTED:
            return info
        try:
            conn = self._api.connection(iface.guid)
        except OSError as exc:
            denied = getattr(exc, "code", None) == ERROR_ACCESS_DENIED
            info["connected"] = denied
            info["state"] = LOCATION_DENIED if denied else "disconnected"
            return info
        info.update(
            connected=True, ssid=conn.ssid, bssid=conn.bssid, signal=conn.signal,
            rx_mbps=conn.rx_mbps, tx_mbps=conn.tx_mbps,
        )
        try:
            freq = next((b.freq_mhz for b in self._api.bss_list(iface.guid) if b.bssid == conn.bssid), 0)
            info["band"] = band_and_channel(freq)[0]
        except OSError:
            pass
        return info

    def scan(self, active: bool = True) -> dict[str, Any]:
        try:
            iface = self._interface()
            if iface is None:
                return self._scan_error("Wi-Fi kartı bulunamadı.")
            if active:
                self._start_scan(iface.guid)
            entries = self._api.bss_list(iface.guid)
            auth = self._api.auth_algorithms(iface.guid)
        except OSError as exc:
            return self._scan_error(_error_text(exc))
        wifi = self.status()
        aps = rank_access_points(entries, auth, wifi["bssid"])
        gsb = [a for a in aps if a["is_gsb"]]
        return {
            "ok": True,
            "aps": aps,
            "gsb_count": len(gsb),
            "total_count": len(aps),
            "current_ssid": wifi["ssid"],
            "current_bssid": wifi["bssid"],
            "current_signal": wifi["signal"],
            "best_gsb": gsb[0] if gsb else None,
            "scanned_at": int(time.time()),
        }

    def _start_scan(self, guid: str) -> None:
        try:
            self._api.scan(guid)
        except OSError as exc:
            if getattr(exc, "code", None) == ERROR_ACCESS_DENIED:
                raise
            return  # a busy adapter still has its cached list
        self._sleep(1.3)

    @staticmethod
    def _scan_error(message: str) -> dict[str, Any]:
        return {"ok": False, "error": message, "aps": [], "gsb_count": 0, "current_bssid": ""}

    def ssids(self) -> list[str]:
        try:
            iface = self._interface()
            entries = self._api.bss_list(iface.guid) if iface else []
        except OSError:
            return []
        return list(dict.fromkeys(b.ssid for b in entries if b.ssid))

    def _profile_for(self, guid: str, ssid: str, target_ssid: str = "") -> str | None:
        """Existing profile name, or a new open profile for GSB networks and the configured target."""
        for name in self._api.profiles(guid):
            if name.lower() == ssid.lower():
                return name
        if not is_gsb_ssid(ssid) and ssid.lower() != target_ssid.lower():
            return None
        self._api.set_profile(guid, build_open_profile(ssid))
        return ssid

    def connect(self, ssid: str = "GSBWIFI", timeout: float = 18.0, target_ssid: str = "") -> dict[str, Any]:
        current = self.status()
        if current["connected"] and current["ssid"].lower() == ssid.lower():
            return {"ok": True, "message": f"Zaten {ssid} ağına bağlısınız."}
        result = self._connect(ssid, None, timeout, target_ssid)
        return {"ok": result["ok"], "message": result["message"]}

    def connect_ap(self, ssid: str, bssid: str, timeout: float = 14.0, target_ssid: str = "") -> dict[str, Any]:
        target = normalize_bssid(bssid)
        if not target:
            return {"ok": False, "message": "Geçersiz modem adresi.", "exact_bssid": False}
        return self._connect(ssid, target, timeout, target_ssid)

    def _connect(self, ssid: str, bssid: str | None, timeout: float, target_ssid: str) -> dict[str, Any]:
        def result(ok: bool, message: str, exact: bool = False) -> dict[str, Any]:
            return {"ok": ok, "message": message, "exact_bssid": exact}

        previous = None
        try:
            iface = self._interface()
            if iface is None:
                return result(False, "Wi-Fi kartı bulunamadı.")
            profile = self._profile_for(iface.guid, ssid, target_ssid)
            if profile is None:
                return result(False, f"'{ssid}' için kayıtlı Windows Wi-Fi profili bulunamadı.")
            if iface.state == STATE_CONNECTED:
                try:
                    previous = self._api.connection(iface.guid).profile or None
                except OSError:
                    pass
            # Windows re-associates to another AP only after a disconnect. Without a known way back, stay connected.
            if bssid and previous:
                self._api.disconnect(iface.guid)
                self._sleep(0.5)
        except (OSError, ValueError) as exc:
            text = _error_text(exc) if isinstance(exc, OSError) else str(exc)
            return result(False, f"Wi-Fi bağlantısı hazırlanamadı: {text}")

        try:
            self._api.connect(iface.guid, profile, bssid)
        except OSError as exc:
            back = self._go_back(iface.guid, previous)
            return result(False, f"Wi-Fi bağlantısı Windows tarafından reddedildi: {_error_text(exc)}{back}")

        start = self._clock()
        while (elapsed := self._clock() - start) < timeout:
            info = self.status()
            if info["connected"] and info["state"] == LOCATION_DENIED and elapsed >= 4:
                return result(True, "Wi-Fi bağlandı ancak konum izni kapalı olduğu için ağ adı doğrulanamadı.")
            if info["connected"] and info["ssid"].lower() == ssid.lower():
                if not bssid:
                    return result(True, f"{ssid} ağına bağlanıldı.")
                if info["bssid"] == bssid:
                    return result(True, "Seçtiğiniz modeme bağlanıldı.", True)
                if elapsed >= 4:  # give the driver time to settle on the requested AP
                    other = info["bssid"] or "adresi bilinmeyen"
                    return result(True, f"{ssid} ağına bağlanıldı, ama Windows başka bir modem seçti ({other}).")
            self._sleep(0.8)
        back = "" if self.status()["connected"] else self._go_back(iface.guid, previous)
        target = f"{bssid} modemine" if bssid else f"{ssid} ağına"
        return result(False, f"{target} {timeout:g} sn içinde bağlanılamadı.{back}")

    def _go_back(self, guid: str, profile: str | None) -> str:
        if not profile:
            return ""
        try:
            self._api.connect(guid, profile, None)
        except OSError:
            return " Önceki ağa da dönülemedi."
        return " Önceki ağa geri dönülüyor."
