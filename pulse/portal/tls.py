"""Verified TLS contexts for the portal. Nothing here can turn verification off."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import ssl

import certifi
import truststore

INTERMEDIATES = Path(__file__).with_name("ca") / "gsb_intermediates.pem"

ContextFactory = Callable[[], ssl.SSLContext]


def system_context() -> ssl.SSLContext:
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def bundled_context(roots: str | Path | None = None, intermediates: str | Path = INTERMEDIATES) -> ssl.SSLContext:
    """certifi roots, plus intermediates that only help to build the chain."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(roots or certifi.where()))
    context.load_verify_locations(cafile=str(intermediates))
    # With this flag OpenSSL would accept an intermediate as a trust anchor.
    context.verify_flags &= ~ssl.VERIFY_X509_PARTIAL_CHAIN
    return context


def context_factories(chain_fallback: bool = True) -> tuple[ContextFactory, ...]:
    """In order of preference; `chain_fallback` is the `tls_chain_fallback` setting."""
    return (system_context, bundled_context) if chain_fallback else (system_context,)


def is_certificate_error(exc: BaseException) -> bool:
    """True only for a failed certificate check, not for a dropped handshake."""
    pending: list[object] = [exc]
    while pending:
        item = pending.pop()
        if isinstance(item, ssl.SSLCertVerificationError):
            return True
        if isinstance(item, BaseException):
            pending += [*item.args, getattr(item, "reason", None)]
    return False
