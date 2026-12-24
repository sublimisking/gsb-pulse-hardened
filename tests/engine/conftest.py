import pytest

from tests.engine.engine_fakes import Time, World, dorm
from tests.fakeportal import FakePortal


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.service.stop()
    w.service.close_log()


@pytest.fixture
def time():
    return Time()


@pytest.fixture
def portal(time):
    with FakePortal(clock=time.clock) as p:
        yield p
    assert p.errors == []


@pytest.fixture
def home(tmp_path, portal, time):
    w = dorm(tmp_path, portal, time)
    w.add()
    yield w
    w.service.stop()
    w.service.close_log()
