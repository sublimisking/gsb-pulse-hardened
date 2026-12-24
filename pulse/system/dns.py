"""IPv4 DNS of the Wi-Fi adapter: read, apply, restore, flush, benchmark (no localized text)."""

from __future__ import annotations

import ctypes
import ipaddress
import json
import os
import queue
import re
import socket
import struct
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from pulse.system import paths

PORTAL_HOST = "wifi.gsb.gov.tr"

DNS_PRESETS: list[dict[str, Any]] = [
    {
        "id": "dhcp",
        "name": "Otomatik (yurdun DNS'i)",
        "desc": "Özel DNS kullanmaz. Giriş sayfası ve kota için en uygunu budur.",
        "primary": "",
        "secondary": "",
        "tag": "Önerilen",
    },
    {
        "id": "cloudflare",
        "name": "Cloudflare",
        "desc": "Hızlı, gizliliğe önem verir",
        "primary": "1.1.1.1",
        "secondary": "1.0.0.1",
        "tag": "Hızlı",
    },
    {
        "id": "google",
        "name": "Google Public DNS",
        "desc": "Google'ın DNS'i",
        "primary": "8.8.8.8",
        "secondary": "8.8.4.4",
        "tag": "Kararlı",
    },
    {
        "id": "quad9",
        "name": "Quad9 Güvenlik",
        "desc": "Zararlı siteleri engeller",
        "primary": "9.9.9.9",
        "secondary": "149.112.112.112",
        "tag": "Güvenli",
    },
    {
        "id": "adguard",
        "name": "AdGuard DNS",
        "desc": "Reklamları ve izleyicileri engeller",
        "primary": "94.140.14.14",
        "secondary": "94.140.15.15",
        "tag": "Reklamsız",
    },
    {
        "id": "opendns",
        "name": "Cisco OpenDNS",
        "desc": "Başka bir DNS seçeneği",
        "primary": "208.67.222.222",
        "secondary": "208.67.220.220",
        "tag": "Alternatif",
    },
]
KNOWN_PUBLIC_DNS = {p[key] for p in DNS_PRESETS for key in ("primary", "secondary") if p[key]}
PRESET_SERVERS = [[p["primary"], p["secondary"]] for p in DNS_PRESETS if p["primary"]]

# WARP points adapters at its own local proxy while connected; that is never a state worth restoring.
WARP_PROXY_DNS = {"127.0.2.2", "127.0.2.3"}

IF_TYPE_ETHERNET = 6
IF_TYPE_WIFI = 71


class UacRefused(OSError):
    """The user said no to the Windows prompt."""


class ElevatedTimeout(OSError):
    """The elevated process is still running."""


@dataclass(frozen=True)
class Adapter:
    guid: str
    index: int
    name: str
    if_type: int
    up: bool
    has_gateway: bool
    metric: int
    dns: tuple[str, ...] = ()


# -- Windows access -----------------------------------------------------------


class _SocketAddress(ctypes.Structure):
    _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]


class _DnsServer(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.ULONG), ("Reserved", wintypes.DWORD),
        ("Next", ctypes.c_void_p), ("Address", _SocketAddress),
    ]


class _AdapterAddresses(ctypes.Structure):  # leading part of IP_ADAPTER_ADDRESSES_LH
    _fields_ = [
        ("Length", wintypes.ULONG),
        ("IfIndex", wintypes.DWORD),
        ("Next", ctypes.c_void_p),
        ("AdapterName", ctypes.c_char_p),
        ("FirstUnicastAddress", ctypes.c_void_p),
        ("FirstAnycastAddress", ctypes.c_void_p),
        ("FirstMulticastAddress", ctypes.c_void_p),
        ("FirstDnsServerAddress", ctypes.c_void_p),
        ("DnsSuffix", wintypes.LPWSTR),
        ("Description", wintypes.LPWSTR),
        ("FriendlyName", wintypes.LPWSTR),
        ("PhysicalAddress", ctypes.c_ubyte * 8),
        ("PhysicalAddressLength", wintypes.ULONG),
        ("Flags", wintypes.ULONG),
        ("Mtu", wintypes.ULONG),
        ("IfType", wintypes.DWORD),
        ("OperStatus", ctypes.c_int),
        ("Ipv6IfIndex", wintypes.DWORD),
        ("ZoneIndices", wintypes.ULONG * 16),
        ("FirstPrefix", ctypes.c_void_p),
        ("TransmitLinkSpeed", ctypes.c_ulonglong),
        ("ReceiveLinkSpeed", ctypes.c_ulonglong),
        ("FirstWinsServerAddress", ctypes.c_void_p),
        ("FirstGatewayAddress", ctypes.c_void_p),
        ("Ipv4Metric", wintypes.ULONG),
    ]


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


def _ipv4_servers(address: int | None) -> tuple[str, ...]:
    found = []
    while address:
        entry = _DnsServer.from_address(address)
        sockaddr = ctypes.string_at(entry.Address.lpSockaddr, 8) if entry.Address.iSockaddrLength >= 8 else b""
        if sockaddr[:2] == struct.pack("<H", socket.AF_INET):
            found.append(socket.inet_ntoa(sockaddr[4:8]))
        address = entry.Next
    return tuple(found)


class WindowsDns:
    """Port to the operating system. Only `run_elevated` can change anything."""

    def adapters(self) -> list[Adapter]:
        fn = ctypes.WinDLL("iphlpapi", winmode=0x800).GetAdaptersAddresses
        fn.argtypes = [wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.POINTER(wintypes.ULONG)]
        fn.restype = wintypes.ULONG
        flags = 0x1 | 0x2 | 0x4 | 0x80  # skip unicast, anycast, multicast; include gateways
        size = wintypes.ULONG(32768)
        for _ in range(4):
            buf = ctypes.create_string_buffer(size.value)
            code = fn(socket.AF_INET, flags, None, buf, ctypes.byref(size))
            if code != 111:  # ERROR_BUFFER_OVERFLOW: size now holds the needed length
                break
        if code == 232:  # ERROR_NO_DATA
            return []
        if code:
            raise OSError(code, "GetAdaptersAddresses")
        found, address = [], ctypes.addressof(buf)
        while address:
            a = _AdapterAddresses.from_address(address)
            found.append(Adapter(
                a.AdapterName.decode("ascii"), a.IfIndex, a.FriendlyName or "", a.IfType, a.OperStatus == 1,
                bool(a.FirstGatewayAddress), a.Ipv4Metric, _ipv4_servers(a.FirstDnsServerAddress),
            ))
            address = a.Next
        return found

    def static_servers(self, guid: str) -> str:
        """Raw static DNS value of an adapter; empty means automatic."""
        base = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{base}\{guid}") as key:
            for name in ("ProfileNameServer", "NameServer"):
                try:
                    value = winreg.QueryValueEx(key, name)[0]
                except FileNotFoundError:
                    continue
                if value:
                    return str(value)
        return ""

    def is_admin(self) -> bool:
        return bool(ctypes.WinDLL("shell32", winmode=0x800).IsUserAnAdmin())

    def flush(self) -> bool:
        fn = ctypes.WinDLL("dnsapi", winmode=0x800).DnsFlushResolverCache
        fn.argtypes, fn.restype = [], wintypes.BOOL
        return bool(fn())

    def ipconfig_flush(self) -> bool:
        done = subprocess.run(
            [str(paths.system_exe("ipconfig.exe")), "/flushdns"], capture_output=True, timeout=6,
            stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return done.returncode == 0

    def run_elevated(self, exe: Path, parameters: str, timeout: float) -> int:
        """Run through UAC, wait, return the exit code."""
        shell = ctypes.WinDLL("shell32", use_last_error=True, winmode=0x800).ShellExecuteExW
        shell.argtypes, shell.restype = [ctypes.POINTER(_ShellExecuteInfo)], wintypes.BOOL
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.GetExitCodeProcess.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]

        info = _ShellExecuteInfo()
        info.cbSize = ctypes.sizeof(info)
        info.fMask = 0x40 | 0x100 | 0x400  # keep process handle, wait for launch, no error dialog
        info.lpVerb, info.lpFile, info.lpParameters = "runas", str(exe), parameters
        info.lpDirectory = str(paths.system_dir())
        if not shell(ctypes.byref(info)):
            error = ctypes.get_last_error()
            if error == 1223:  # ERROR_CANCELLED
                raise UacRefused(error, "UAC")
            raise OSError(error, "ShellExecuteEx")
        if not info.hProcess:
            raise OSError("no process handle")
        try:
            waited = kernel.WaitForSingleObject(info.hProcess, int(timeout * 1000))
            if waited == 0x102:
                raise ElevatedTimeout("elevated command")
            code = wintypes.DWORD()
            if waited or not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
                raise OSError(ctypes.get_last_error(), "elevated command")
            return code.value
        finally:
            kernel.CloseHandle(info.hProcess)


# -- Pure helpers -------------------------------------------------------------


def pick_wifi(adapters: Iterable[Adapter], wifi_guid: str | None) -> Adapter | None:
    adapters = list(adapters)
    if wifi_guid:
        return next((a for a in adapters if a.guid.lower() == wifi_guid.lower()), None)
    wireless = [a for a in adapters if a.if_type == IF_TYPE_WIFI]
    return max(wireless, key=lambda a: (a.up, a.has_gateway), default=None)


def pick_traffic(adapters: Iterable[Adapter], wifi_guid: str | None) -> Adapter | None:
    """Wi-Fi if it is up, otherwise the wired adapter that carries the default route."""
    adapters = list(adapters)
    wifi = pick_wifi(adapters, wifi_guid)
    if wifi and wifi.up:
        return wifi
    wired = [a for a in adapters if a.if_type == IF_TYPE_ETHERNET and a.up and a.has_gateway]
    return min(wired, key=lambda a: a.metric, default=None)


def valid_ipv4(value: Any) -> str:
    """Canonical address, or ValueError. Refuses addresses that can never be a DNS server."""
    if not isinstance(value, str):
        raise ValueError("DNS address must be text")
    address = ipaddress.IPv4Address(value)
    if address.is_unspecified or address.is_multicast or address.is_reserved:
        raise ValueError("not a usable DNS address")
    return str(address)


def build_dns_parameters(changes: Iterable[tuple[int, Iterable[str]]]) -> str:
    """powershell.exe parameters that set the IPv4 DNS of adapters; no servers means automatic.

    The only variable parts are integers and canonical IPv4 literals. Every step's exit code is checked.
    """
    steps = []
    for index, servers in changes:
        if type(index) is not int or not 0 < index < 2**32:
            raise ValueError("invalid interface index")
        if isinstance(servers, (str, bytes)):
            raise ValueError("servers must be a list")
        addresses = [valid_ipv4(s) for s in servers]
        target = f"dnsservers name={index}"
        if not addresses:
            steps.append(f"set {target} source=dhcp")
            continue
        steps.append(f"set {target} source=static address={addresses[0]} validate=no")
        steps += [f"add {target} address={a} index={n} validate=no" for n, a in enumerate(addresses[1:], 2)]
    if not steps:
        raise ValueError("nothing to change")
    script = "$n=[Environment]::SystemDirectory+'\\netsh.exe'; "
    script += " ".join(f"& $n interface ipv4 {s}; if($LASTEXITCODE){{exit 1}};" for s in steps)
    return f'-NoProfile -NonInteractive -Command "{script} exit 0"'


def _build_query(domain: str) -> bytes:
    name = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.split(".")) + b"\0"
    return os.urandom(2) + b"\x01\x00" + struct.pack(">HHHH", 1, 0, 0, 0) + name + struct.pack(">HH", 1, 1)


def query_dns(
    server: str, domain: str, timeout: float = 1.5, make_socket: Callable[..., Any] = socket.socket
) -> dict[str, Any]:
    """One UDP query: latency, and whether the name really resolved."""
    failed = {"latency_ms": None, "resolved": False}
    packet = _build_query(domain)
    try:
        with make_socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            start = time.perf_counter()
            sock.sendto(packet, (server, 53))
            data, _ = sock.recvfrom(512)
            elapsed = max(1, round((time.perf_counter() - start) * 1000))
    except OSError:
        return failed
    if len(data) < 12 or data[:2] != packet[:2]:
        return failed
    flags, _, answers = struct.unpack(">HHH", data[2:8])
    return {"latency_ms": elapsed, "resolved": flags & 0x0F == 0 and answers > 0}


def resolve_portal_ip(timeout: float = 3.0, resolver: Callable[[str], str] = socket.gethostbyname) -> str:
    """Portal address from the system resolver, or empty. The lookup itself cannot be cancelled."""
    answer: queue.Queue[str] = queue.Queue()

    def work() -> None:
        try:
            answer.put(resolver(PORTAL_HOST))
        except OSError:
            answer.put("")

    threading.Thread(target=work, daemon=True).start()
    try:
        return answer.get(timeout=timeout)
    except queue.Empty:
        return ""


def benchmark(
    query: Callable[[str, str], dict[str, Any]] = query_dns, resolve: Callable[[], str] = resolve_portal_ip
) -> dict[str, Any]:
    results = []
    for preset in DNS_PRESETS:
        server = preset["primary"]
        if not server:
            continue
        public, portal = query(server, "cloudflare.com"), query(server, PORTAL_HOST)
        results.append({
            "id": preset["id"],
            "name": preset["name"],
            "primary": server,
            "latency_ms": public["latency_ms"],
            "gsb_resolved": portal["resolved"],
            "gsb_resolve_ms": portal["latency_ms"] if portal["resolved"] else None,
            "reachable": public["latency_ms"] is not None,
        })
    reachable = [r for r in results if r["reachable"]]
    return {
        "results": results,
        "fastest": min(reachable, key=lambda r: r["latency_ms"], default=None),
        "system_gsb_ip": resolve(),
    }


# -- Public class -------------------------------------------------------------


class Dns:
    """DNS of the active Wi-Fi adapter. `state_path` keeps the settings from before our first change."""

    def __init__(
        self,
        state_path: Path,
        wifi_guid: Callable[[], str | None],
        system: Any = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._state_path = Path(state_path)
        self._wifi_guid = wifi_guid
        self._system = system or WindowsDns()
        self._sleep = sleep

    def _adapter(self) -> Adapter | None:
        try:
            return pick_wifi(self._system.adapters(), self._wifi_guid())
        except OSError:
            return None

    def _read(self, adapter: Adapter) -> tuple[str, list[str]]:
        try:
            raw = self._system.static_servers(adapter.guid)
        except OSError:
            return "unknown", list(adapter.dns)
        static = [s for s in re.split(r"[,\s]+", raw) if s]
        return ("static", static) if static else ("dhcp", list(adapter.dns))

    def status(self) -> dict[str, Any]:
        adapter = self._adapter()
        mode, servers = self._read(adapter) if adapter else ("unknown", [])
        preset = "custom"
        if mode == "dhcp":
            preset = "dhcp"
        elif servers:
            preset = next((p["id"] for p in DNS_PRESETS if p["primary"] == servers[0]), "custom")
        return {
            "interface": adapter.name if adapter else "Wi-Fi",
            "mode": mode,
            "servers": servers,
            "preset_id": preset,
            "custom_dns_on": mode == "static",
            "using_public_dns": any(s in KNOWN_PUBLIC_DNS for s in servers),
            "is_admin": self._system.is_admin(),
            "presets": DNS_PRESETS,
        }

    # Saved state: {adapter guid: [previous static servers], empty list = automatic}

    def _read_state(self) -> tuple[dict[str, list[str]], dict[str, Any], bool]:
        """Good entries, bad entries, and whether the file as a whole is unreadable."""
        good: dict[str, list[str]] = {}
        bad: dict[str, Any] = {}
        try:
            entries = json.loads(self._state_path.read_text(encoding="utf-8")).items()
        except FileNotFoundError:
            return good, bad, False
        except (ValueError, AttributeError):
            return good, bad, True
        for guid, servers in entries:
            try:
                if not isinstance(servers, list):
                    raise ValueError
                good[guid] = [valid_ipv4(s) for s in servers]
            except ValueError:
                bad[guid] = servers
        return good, bad, False

    def _load(self) -> dict[str, list[str]]:
        return self._read_state()[0]

    def _save(self, saved: dict[str, list[str]]) -> None:
        saved = {**self._read_state()[1], **saved}  # a bad entry is kept, not silently dropped
        if not saved:
            self._state_path.unlink(missing_ok=True)
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._state_path.with_suffix(".tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(saved, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self._state_path)

    def apply(self, primary: str, secondary: str = "") -> dict[str, Any]:
        try:
            servers = [valid_ipv4((primary or "").strip())]
        except ValueError:
            return _result(False, "Birinci DNS için geçerli bir adres yazın (örneğin 1.1.1.1).")
        if (secondary or "").strip():
            try:
                servers.append(valid_ipv4(secondary.strip()))
            except ValueError:
                return _result(False, "İkinci DNS adresi geçerli değil.")
        return self._change(list(dict.fromkeys(servers)))

    def set_automatic(self) -> dict[str, Any]:
        """Force DHCP DNS, for the `dhcp` preset and "disable DNS to see the quota"."""
        return self._change([])

    def restore(self) -> dict[str, Any]:
        """Master switch off: back to what the adapter had before our first change, or DHCP if unknown."""
        adapter = self._adapter()
        already_off = adapter is None or self._static(adapter) == []
        return self._change([] if already_off else self._load().get(adapter.guid, []))

    def _change(self, servers: list[str]) -> dict[str, Any]:
        adapter = self._adapter()
        if adapter is None:
            return _result(False, "Wi-Fi bağdaştırıcısı bulunamadı.")
        mode, current = self._read(adapter)
        if mode == "unknown":
            return _result(False, "Mevcut DNS ayarı okunamadığı için değişiklik yapılmadı.")
        before = current if mode == "static" else []
        done = (
            f"'{adapter.name}' DNS sunucuları ayarlandı: {', '.join(servers)}" if servers
            else f"'{adapter.name}' için özel DNS kapatıldı, yurdun DNS'i kullanılıyor."
        )
        saved = self._load()
        if before != servers:
            added = adapter.guid not in saved
            if added:
                # A preset with nothing saved was set by an earlier version, so what preceded it was automatic.
                ours = set(before) & WARP_PROXY_DNS or before in PRESET_SERVERS
                saved[adapter.guid] = [] if ours else before
                try:
                    self._save(saved)
                except OSError:
                    return _result(False, "Önceki DNS ayarı kaydedilemediği için değişiklik yapılmadı.")
            try:
                error = self._elevate([(adapter.index, servers)])
            except ElevatedTimeout:  # it may still finish, so keep the saved state
                return _result(False, "Windows izni beklenirken süre doldu.")
            applied = not error and self._verify([(adapter, servers)])
            self._forget_restored([adapter])
            if not applied and added and self._static(adapter) == before:  # nothing changed: nothing to restore
                kept = self._load()
                kept.pop(adapter.guid, None)
                try:
                    self._save(kept)
                except OSError:
                    pass
            if not applied:
                return _result(False, error or "DNS ayarı uygulanamadı: Windows istenen değeri göstermiyor.")
        else:
            self._forget_restored([adapter])
        self._flush_quietly()
        return _result(True, done)

    def _elevate(self, changes: list[tuple[int, list[str]]]) -> str:
        """Empty text on success, otherwise the reason."""
        try:
            code = self._system.run_elevated(paths.powershell_exe(), build_dns_parameters(changes), 30.0)
        except ElevatedTimeout:
            raise
        except UacRefused:
            return "Windows izni verilmedi."
        except (OSError, ValueError) as exc:
            return f"Yönetici komutu başlatılamadı ({type(exc).__name__})."
        return f"Yönetici komutu hata koduyla döndü (kod={code})." if code else ""

    def _verify(self, wanted: list[tuple[Adapter, list[str]]]) -> bool:
        for attempt in range(4):
            if attempt:
                self._sleep(0.5)
            if all(self._static(a) == servers for a, servers in wanted):
                return True
        return False

    def _static(self, adapter: Adapter) -> list[str] | None:
        mode, servers = self._read(adapter)
        return {"static": servers, "dhcp": []}.get(mode)

    def _forget_restored(self, adapters: list[Adapter]) -> None:
        """Drop saved states that are in effect again, whether by restore or because nothing changed."""
        saved = self._load()
        kept = dict(saved)
        for adapter in adapters:
            if adapter.guid in kept and self._static(adapter) == kept[adapter.guid]:
                del kept[adapter.guid]
        if kept != saved:
            try:
                self._save(kept)
            except OSError:
                pass

    def restore_all(self) -> dict[str, Any]:
        """Uninstaller entry: restore every adapter we changed, with at most one UAC prompt."""
        saved, bad, damaged = self._read_state()
        try:
            present = [a for a in self._system.adapters() if a.guid in saved]
        except OSError:
            return _result(False, "Ağ bağdaştırıcıları okunamadı.")
        pending = [(a, saved[a.guid]) for a in present if self._static(a) != saved[a.guid]]
        error = ""
        if pending:
            try:
                error = self._elevate([(a.index, servers) for a, servers in pending])
            except ElevatedTimeout:
                return _result(False, "Windows izni beklenirken süre doldu.")
        restored = not error and self._verify(pending)
        self._forget_restored(present)
        if not restored:
            return _result(False, error or "DNS ayarı geri yüklenemedi.")
        self._flush_quietly()
        lost = {g for g, servers in saved.items() if servers} - {a.guid for a in present}
        if damaged or bad or lost:  # a gone adapter counts only if it had servers of its own to get back
            return _result(False, "Kayıtlı DNS ayarlarının bir kısmı geri yüklenemedi.")
        return _result(True, "Önceki DNS ayarları geri yüklendi." if pending else "Geri yüklenecek DNS ayarı yok.")

    def _flush_quietly(self) -> bool:
        try:
            return self._system.flush()
        except (OSError, AttributeError):
            return False

    def flush(self) -> dict[str, Any]:
        cleared = _result(True, "Windows DNS önbelleği temizlendi.")
        if self._flush_quietly():
            return cleared
        try:
            if self._system.ipconfig_flush():
                return cleared
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            code = self._system.run_elevated(paths.system_exe("ipconfig.exe"), "/flushdns", 15.0)
        except UacRefused:
            return _result(False, "Windows izni verilmedi.")
        except OSError:
            return _result(False, "DNS önbelleği temizlenemedi.")
        if code:
            return _result(False, f"Yönetici komutu hata koduyla döndü (kod={code}).")
        return _result(True, "Windows DNS önbelleği yönetici izniyle temizlendi.")


def _result(ok: bool, message: str) -> dict[str, Any]:
    return {"ok": ok, "message": message}


def restore_dns_entry(state_path: Path, system: Any = None) -> int:
    """Exit code for the uninstaller's `--restore-dns` flag: 0 restored or nothing to do, 1 failed."""
    return 0 if Dns(state_path, lambda: None, system).restore_all()["ok"] else 1
