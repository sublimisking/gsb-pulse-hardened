import threading
import time
from contextlib import contextmanager

import pytest
import requests

from pulse.system import probes


class Response:
    def __init__(self, status=204, body=b"", headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def iter_content(self, chunk_size):
        return iter([self.body[i:i + chunk_size] for i in range(0, len(self.body), chunk_size)])

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class Net:
    def __init__(self, google=None, gstatic=None, msft=None):
        self.answers = {"clients3": google, "gstatic": gstatic, "msft": msft}
        self.closed = 0

    def __call__(self):
        return self

    def close(self):
        self.closed += 1

    def get(self, url, **kwargs):
        assert kwargs["allow_redirects"] is False
        answer = next(a for key, a in self.answers.items() if key in url)
        if isinstance(answer, threading.Event):
            answer.wait(5)
            answer = None
        if answer is None:
            raise requests.ConnectionError()
        return answer


def outcome(net, **kwargs):
    result = probes.check_internet(make_session=net, **kwargs)
    assert set(result) == {"online", "captive_portal", "latency_ms", "redirect_url"}
    return result["online"], result["captive_portal"], result["redirect_url"]


MSFT = Response(200, b"Microsoft Connect Test")
LOGIN = Response(302, headers={"Location": "https://portal/login"})


@pytest.mark.parametrize("answers,expected", [
    ((Response(204),), (True, False, None)),
    ((None, Response(204)), (True, False, None)),
    ((None, None, MSFT), (True, False, None)),
    ((LOGIN,), (False, True, "https://portal/login")),
    ((Response(200, b"<html>"),), (False, True, None)),
    ((None, None, Response(200, b"<html>")), (False, True, probes.CONNECTIVITY_PROBES[2][0])),
    ((Response(503), None, LOGIN), (False, True, "https://portal/login")),
    ((LOGIN, Response(204), MSFT), (False, True, "https://portal/login")),
    ((), (False, False, None)),
])
def test_connectivity_rules(answers, expected):
    assert outcome(Net(*answers)) == expected


def test_total_time_limit():
    stuck = threading.Event()
    start = time.monotonic()
    assert outcome(Net(stuck, stuck, MSFT), total=0.2) == (True, False, None)
    assert outcome(Net(stuck, stuck, stuck), total=0.2) == (False, False, None)
    assert time.monotonic() - start < 2
    stuck.set()


def test_first_probe_does_not_wait_for_the_rest():
    stuck = threading.Event()
    start = time.monotonic()
    assert outcome(Net(Response(204), stuck, stuck), total=4) == (True, False, None)
    assert time.monotonic() - start < 2
    stuck.set()


def test_sessions_ignore_environment():
    session = probes.new_session()
    assert session.trust_env is False
    session.close()


def test_ping_suite():
    @contextmanager
    def connect(address, timeout):
        if address[0] == "8.8.8.8":
            raise OSError
        yield

    result = probes.ping_suite(connect=connect)
    assert [(r["name"], r["ok"]) for r in result["results"]] == [
        ("GSB giriş sayfası", True), ("Cloudflare", True), ("Google DNS", False), ("Steam CDN", True)]
    assert result["results"][2]["ms"] is None and result["results"][0]["ms"] >= 1
    assert isinstance(result["ts"], int)


class SpeedNet:
    def __init__(self, seconds_per_chunk=0.0, status=200, upload_status=200):
        self.headers, self.now, self.sent, self.closed = {}, 0.0, 0, False
        self.step, self.status, self.upload_status = seconds_per_chunk, status, upload_status

    def __call__(self):
        return self

    def clock(self):
        return self.now

    def close(self):
        self.closed = True

    def get(self, url, **_):
        response = Response(self.status)

        def endless(chunk_size):
            while True:
                self.now += self.step
                yield b"0" * chunk_size

        response.iter_content = endless
        return response

    def post(self, url, data, timeout):
        self.sent, self.now = len(data), self.now + 1
        return Response(self.upload_status)


def test_speed_test_stays_under_the_shown_cap():
    net = SpeedNet(seconds_per_chunk=0.001)
    result = probes.speed_test(make_session=net, clock=net.clock)
    assert result["ok"] and net.sent == probes.UPLOAD_CAP and net.closed
    assert 9 < result["used_mb"] <= probes.SPEED_TEST_MAX_MB
    assert f"{result['used_mb']} MB kullanıldı" in result["message"]


@pytest.mark.parametrize("step,upload", [(0.2, 256 * 1024), (0.05, 768 * 1024)])
def test_speed_test_time_cap_and_upload_size(step, upload):
    net = SpeedNet(seconds_per_chunk=step)
    result = probes.speed_test(make_session=net, clock=net.clock)
    assert net.sent == upload and result["used_mb"] < 4


def test_speed_test_failures():
    net = SpeedNet(status=503)
    assert probes.speed_test(make_session=net, clock=net.clock) == {
        "ok": False, "message": "Hız ölçümü sunucusu yanıt vermedi (HTTP 503)."}
    net = SpeedNet(seconds_per_chunk=0.001, upload_status=500)
    result = probes.speed_test(make_session=net, clock=net.clock)
    assert not result["ok"] and result["used_mb"] > 9 and net.closed
