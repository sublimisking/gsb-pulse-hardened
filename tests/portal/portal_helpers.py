"""Shared by the portal tests: a client with fake time and shortened socket timeouts."""

import ssl

from pulse.portal.client import PortalClient
from pulse.portal.tls import bundled_context
from pulse.store.vault import Credentials
from tests.fakeportal import PASSWORD, TC


class FakeTime:
    def __init__(self):
        self.now = 1_000_000.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FastClient(PortalClient):
    """Socket timeouts are real time, so scale them down; the asked values are recorded."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timeouts = []

    def _request(self, session, method, url, timeout, **kwargs):
        self.timeouts.append(timeout)
        scaled = tuple(t * 0.15 for t in timeout) if isinstance(timeout, tuple) else timeout * 0.15
        return super()._request(session, method, url, scaled, **kwargs)


def root_only(portal):
    """Stands in for the system store, which tests must not change."""
    return lambda: ssl.create_default_context(cafile=str(portal.certs.root_pem))


def with_bundle(portal):
    return lambda: bundled_context(portal.certs.root_pem, portal.certs.intermediate_pem)


def make_client(portal, time, *factories):
    return FastClient(portal.base_url, factories or (root_only(portal),), time.clock, time.sleep)


def creds(password=PASSWORD, tc=TC):
    return Credentials("acc1", tc, password)
