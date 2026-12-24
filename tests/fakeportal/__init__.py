"""Fake GSB portal for tests. Written independently of the client."""

from .certs import VARIANTS as TLS_VARIANTS
from .pages import NUMBER_FORMATS, format_quota
from .server import OWNER, PASSWORD, TC, FakePortal, FakeProbe, Request, Scenario

__all__ = [
    "NUMBER_FORMATS", "OWNER", "PASSWORD", "TC", "TLS_VARIANTS",
    "FakePortal", "FakeProbe", "Request", "Scenario", "format_quota",
]
