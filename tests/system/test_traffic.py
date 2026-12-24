from pulse.system.dns import Adapter
from pulse.system.traffic import TrafficMeter, active_adapter_name

MB = 1024 * 1024
WIFI = Adapter("{A}", 1, "Wi-Fi ğ", 71, True, True, 45)
WIFI_OFF = Adapter("{A}", 1, "Wi-Fi ğ", 71, False, False, 45)
WARP = Adapter("{W}", 2, "CloudflareWARP", 53, True, True, 1)
VMNET = Adapter("{V}", 3, "VMnet", 6, True, False, 5)
LAN = Adapter("{L}", 4, "Ethernet", 6, True, True, 25)


def test_measured_adapter():
    assert active_adapter_name("{a}", lambda: [WARP, LAN, WIFI]) == "Wi-Fi ğ"
    assert active_adapter_name("{A}", lambda: [WARP, VMNET, LAN, WIFI_OFF]) == "Ethernet"
    assert active_adapter_name(None, lambda: [WARP, VMNET]) is None


class Rig:
    def __init__(self):
        self.now, self.name = 0.0, "wifi"
        self.io = {"wifi": (100 * MB, 10 * MB), "lan": (500 * MB, 0), "warp": (0, 0)}
        self.meter = TrafficMeter(lambda: self.name, lambda: dict(self.io), lambda: self.now)

    def step(self, seconds=1.0, **moved):
        self.now += seconds
        for name, (rx, tx) in moved.items():
            self.io[name] = (self.io[name][0] + rx, self.io[name][1] + tx)
        return self.meter.sample()


def test_only_the_active_adapter_counts():
    result = Rig().step(wifi=(2 * MB, MB), warp=(2 * MB, MB), lan=(9 * MB, 0))
    assert result == {
        "rx_kbps": 2048.0, "tx_kbps": 1024.0, "session_rx_mb": 2.0, "session_tx_mb": 1.0,
        "session_total_mb": 3.0, "spark_rx": [2048.0], "spark_tx": [1024.0]}


def test_adapter_change_keeps_the_total_without_a_spike():
    rig = Rig()
    rig.step(wifi=(MB, 0))
    rig.name = "lan"
    result = rig.step(seconds=5, lan=(5 * MB, 0))
    assert (result["rx_kbps"], result["session_rx_mb"]) == (1024.0, 6.0)


def test_counter_reset_missing_adapter_and_history_limit():
    rig = Rig()
    rig.io["wifi"] = (0, 0)
    assert rig.step()["rx_kbps"] == 0
    rig.name = None
    assert rig.step(seconds=6)["session_total_mb"] == 0
    for _ in range(50):
        result = rig.step()
    assert len(result["spark_rx"]) == len(result["spark_tx"]) == 40


def test_reset_session():
    rig = Rig()
    rig.step(wifi=(MB, MB))
    rig.meter.reset_session()
    assert rig.step(wifi=(MB, 0))["session_total_mb"] == 1.0
