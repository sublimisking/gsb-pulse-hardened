import ctypes
import http.server
import os
import socket
import subprocess
import threading
import urllib.request
import winreg

import pytest


def _shell_execute():
    ctypes.windll.shell32.ShellExecuteW(None, "open", "guard-probe-does-not-exist", None, None, 0)


def _wlan(name):
    getattr(ctypes.WinDLL("wlanapi"), name)(None, None, None, None)


def _udp():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.sendto(b"x", ("192.0.2.1", 53))


def _tcp():
    with socket.socket() as s:
        s.connect(("192.0.2.1", 443))


# Every probe is harmless even if the guard were broken (invalid handles, TEST-NET, missing files).
@pytest.mark.parametrize(
    "action",
    [
        lambda: subprocess.run(["guard-probe-does-not-exist"]),
        lambda: subprocess.check_output(["guard-probe-does-not-exist"]),
        lambda: os.system("rem"),
        lambda: os.startfile("guard-probe-does-not-exist"),
        _shell_execute,
        lambda: winreg.SetValueEx(0, "x", 0, winreg.REG_SZ, "y"),
        lambda: winreg.CreateKey(0, "guard-probe"),
        lambda: winreg.DeleteValue(0, "guard-probe"),
        lambda: _wlan("WlanConnect"),
        lambda: _wlan("WlanSetProfile"),
        _tcp,
        _udp,
        lambda: socket.getaddrinfo("guard-probe.invalid", 443),
        lambda: ctypes.windll.advapi32["RegSetValueExW"](None, None, 0, 0, None, 0),
        lambda: ctypes.WINFUNCTYPE(ctypes.c_int)(("WinExec", ctypes.windll.kernel32)),
    ],
)
def test_guard_blocks(guard, action):
    with pytest.raises(guard.Violation):
        action()
    assert guard.seen
    guard.seen.clear()


def test_guard_blocks_real_data_dir_and_redirects_it(guard):
    assert os.environ["APPDATA"] != os.path.dirname(guard.real_data_dir)
    with pytest.raises(guard.Violation):
        open(os.path.join(guard.real_data_dir, "guard-probe"))
    guard.seen.clear()


def test_guard_records_a_swallowed_violation_from_a_thread(guard):
    def worker():
        try:
            os.system("rem")
        except BaseException:
            pass

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()
    assert guard.seen == ["os.system"]
    guard.seen.clear()


def test_guard_allows_loopback_server_in_thread():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        assert opener.open(f"http://127.0.0.1:{server.server_port}/").status == 204
    finally:
        server.shutdown()
        server.server_close()
