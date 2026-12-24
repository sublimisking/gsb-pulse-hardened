import subprocess
from pathlib import Path

import pytest

from pulse.system.warp import Warp, parse_status


class Cli:
    def __init__(self, state="Disconnected", code=0, works=True):
        self.state, self.code, self.works, self.now, self.calls = state, code, works, 0.0, []

    def run(self, args, timeout):
        assert args[0].endswith("warp-cli.exe") and timeout > 0
        self.calls.append(args[1])
        if args[1] == "status":
            return 0, f"Status update: {self.state}\nReason: Not connected yet"
        if self.works and not self.code:
            self.state = args[1].capitalize() + "ed"
        return self.code, "Error: daemon"

    def warp(self):
        return Warp(lambda: Path(r"C:\x\warp-cli.exe"), self.run, lambda: self.now, self.sleep)

    def sleep(self, seconds):
        self.now += seconds


@pytest.mark.parametrize("text,state", [
    ("Status update: Connected\nSuccess", "connected"),
    ("Status update: Connected\r\nNetwork: healthy", "connected"),
    ("Success\nStatus: Disconnected\nReason: Manual Disconnection", "disconnected"),
    ("Status update: Disconnected\nReason: was connected", "disconnected"),
    ("Status update: Connecting\nReason: Checking", "connecting"),
    ("Status update: Unable\nReason: not connected", "unknown"),
    ("Error: cannot be connected to the daemon", "unknown"),
    ("", "unknown"),
])
def test_parse_status(text, state):
    assert parse_status(text) == state


def test_not_installed():
    warp = Warp(lambda: None, lambda *_: pytest.fail("must not run"))
    assert warp.status() == {
        "installed": False, "state": "not_installed", "connected": False, "label": "Kurulu Değil"}
    assert not warp.connect()["ok"] and not warp.disconnect()["ok"]


def test_connect_and_disconnect():
    cli = Cli()
    assert cli.warp().connect() == {"ok": True, "message": "Cloudflare WARP bağlantısı aktif."}
    assert cli.warp().status() == {"installed": True, "state": "connected", "connected": True, "label": "WARP Aktif"}
    assert cli.warp().disconnect() == {"ok": True, "message": "Cloudflare WARP kapatıldı."}


def test_failure_and_wait_limit():
    assert not Cli(code=1).warp().connect()["ok"]
    cli = Cli(works=False)
    assert "gönderildi" in cli.warp().connect(wait=3)["message"]
    assert 3 <= cli.now < 4


def test_hanging_cli():
    def run(args, timeout):
        raise subprocess.TimeoutExpired(args, timeout)

    warp = Warp(lambda: Path("warp-cli.exe"), run)
    assert warp.status()["state"] == "unknown" and not warp.connect()["ok"]
