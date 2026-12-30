"""The portal accepting a login is not the internet working: success is announced only once it does."""

from pulse.engine import INTERNET_WAIT_SECONDS, NO_INTERNET_YET, WAITING_FOR_INTERNET
from pulse.version import APP_NAME
from tests.engine.engine_fakes import page


def internet_after(world, seconds):
    """Captive until `seconds` of virtual time have passed since the first probe."""
    since = []

    def answer():
        since.append(world.time.now)
        return "online" if world.time.now - since[0] >= seconds else "captive"

    world.probes.answer = answer


def test_success_waits_for_the_internet(world):
    world.add()
    internet_after(world, 20)
    start, seen = world.time.now, []
    world.service._engine.emit = _spy(world, seen)
    result = world.service.connect()
    assert result["ok"] and "online" not in result and result["message"] == "Bağlandı"
    (at, notice), = seen
    assert notice["title"] == APP_NAME and at - start >= 20
    assert WAITING_FOR_INTERNET in [s["busy_message"] for s in world.of("state") if s["busy"]]
    assert any("saniye sonra" in entry["message"] for entry in world.service.get_logs())


def test_no_internet_is_said_plainly(world):
    world.add()
    world.net = "captive"
    start = world.time.now
    result = world.service.connect()
    assert result["ok"] and result["online"] is False and result["message"] == NO_INTERNET_YET
    assert INTERNET_WAIT_SECONDS <= world.time.now - start < INTERNET_WAIT_SECONDS + 10
    assert [n["message"] for n in world.of("notify")] == [NO_INTERNET_YET]


def test_an_empty_quota_is_not_waited_for(world):
    world.add()
    world.net = "captive"
    world.client.status = lambda **kwargs: page(left=0.0)
    start = world.time.now
    result = world.service.connect()
    assert result["online"] is False and world.time.now - start < 10


def test_a_logout_ends_the_wait(world):
    world.add()
    engine = world.engine

    def answer():
        if engine._op and engine._op.message and not engine._after:
            engine._after = _logout_command(engine)  # what `call(..., patient=True)` does from another thread
        return "captive"

    world.probes.answer = answer
    start = world.time.now
    result = world.service.connect()
    assert result["online"] is False and world.time.now - start < 10 and world.of("notify") == []


def test_autopilot_waits_too(world):
    world.add()
    internet_after(world, 12)
    world.run(120)
    assert [n["title"] for n in world.of("notify")] == [APP_NAME]
    assert any("saniye sonra" in entry["message"] for entry in world.service.get_logs())


def _spy(world, seen):
    emit = world.service._engine.emit

    def spy(kind, payload):
        if kind == "notify":
            seen.append((world.time.now, payload))
        emit(kind, payload)

    return spy


def _logout_command(engine):
    from concurrent.futures import Future

    from pulse.worker import Command

    return Command(engine._logout, "Oturum kapatılıyor…", Future())
