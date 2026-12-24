"""TLS rules: verification, chain fallback, dropped handshakes, ignored environment settings."""

import hashlib
import socket
import ssl
import threading
import warnings

import certifi
from cryptography import x509
from cryptography.hazmat.primitives import serialization
import pytest
import requests
import truststore

from portal_helpers import FakeTime, creds, make_client, root_only, with_bundle
from pulse.portal import tls
from pulse.portal.client import PortalClient
from tests.fakeportal import FakePortal


def load(path):
    with warnings.catch_warnings():  # one certifi root has a non-positive serial number
        warnings.simplefilter("ignore")
        with open(path, "rb") as f:
            return x509.load_pem_x509_certificates(f.read())


def test_bundled_intermediates_chain_to_a_certifi_root():
    sub, ca = load(tls.INTERMEDIATES)
    sub.verify_directly_issued_by(ca)
    root = next(r for r in load(certifi.where()) if r.subject == ca.issuer)
    ca.verify_directly_issued_by(root)
    assert root.subject == root.issuer
    readme = (tls.INTERMEDIATES.parent / "README.md").read_text(encoding="utf-8")
    for cert in (sub, ca, root):
        assert hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest() in readme


def test_default_contexts_always_verify():
    system, bundled = (factory() for factory in tls.context_factories())
    assert isinstance(system, truststore.SSLContext)
    for context in (system, bundled):
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert not bundled.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
    assert tls.context_factories(chain_fallback=False) == (tls.system_context,)


def handshake(portal, context):
    with socket.create_connection((portal.host, portal.port), timeout=5) as sock:
        with context.wrap_socket(sock, server_hostname=portal.host):
            return True


def test_intermediate_alone_is_never_a_trust_anchor():
    with FakePortal() as portal:
        only = portal.certs.intermediate_pem
        with pytest.raises(ssl.SSLCertVerificationError):
            handshake(portal, tls.bundled_context(certifi.where(), only))
        with pytest.raises(ssl.SSLCertVerificationError):
            handshake(portal, tls.bundled_context(only, only))
        # The flag is what makes the difference: Python's defaults would accept it.
        assert handshake(portal, ssl.create_default_context(cafile=str(only)))


@pytest.mark.parametrize("variant", ["wrong_name", "expired", "unknown_root"])
def test_bad_certificate_stops_before_anything_is_sent(variant):
    with FakePortal(tls=variant) as portal:
        time = FakeTime()
        client = make_client(portal, time, root_only(portal), with_bundle(portal))
        result = client.login(creds())
        assert (result.status, result.posted) == ("ssl_error", False)
        assert "şifreniz gönderilmedi" in result.message
        assert time.sleeps == [] and portal.requests == []
        status = client.status()
        assert not status.reachable and "doğrulanamadı" in status.error
        assert not client.logout().confirmed
        assert portal.requests == []


def test_valid_chain_needs_no_fallback():
    with FakePortal() as portal:
        def never():
            raise AssertionError("fallback used")
        assert make_client(portal, FakeTime(), root_only(portal), never).login(creds()).status == "connected"


@pytest.mark.parametrize("fallback", [True, False])
def test_missing_intermediate_works_only_with_the_fallback(fallback):
    with FakePortal(tls="missing_intermediate") as portal:
        factories = [root_only(portal)] + ([with_bundle(portal)] if fallback else [])
        result = make_client(portal, FakeTime(), *factories).login(creds())
        assert result.status == ("connected" if fallback else "ssl_error")
        assert portal.credential_posts == (1 if fallback else 0)


def test_working_context_is_remembered():
    with FakePortal(tls="missing_intermediate") as portal:
        used = []

        def primary():
            used.append(1)
            return root_only(portal)()

        client = make_client(portal, FakeTime(), primary, with_bundle(portal))
        assert client.status().reachable and client.status().reachable
        assert len(used) == 1


def test_dropped_handshakes_are_retried():
    with FakePortal() as portal:
        portal.fail("tls_drop", 2)
        result = make_client(portal, FakeTime()).login(creds(), peak_mode=False)
        assert result.status == "connected" and portal.credential_posts == 1


def test_only_dropped_handshakes_is_unreachable_not_ssl_error():
    with FakePortal() as portal:
        portal.fail("tls_drop", 50)
        client = make_client(portal, FakeTime(), root_only(portal), with_bundle(portal))
        result = client.login(creds(), retries=3)
        assert (result.status, result.posted) == ("unreachable", False)


def test_certificate_failing_at_the_password_post_sends_nothing():
    """The login page comes from a good server, then the connection is taken over."""
    with FakePortal() as good, FakePortal(tls="unknown_root") as rogue:
        client = make_client(good, FakeTime(), root_only(good), with_bundle(good))
        original = client._request

        def hijack(session, method, url, timeout, **kwargs):
            if method == "POST":
                session.close()
                client._origin, client._port = rogue.base_url, rogue.port
                client._mount(session, 0)
                url = url.replace(good.base_url, rogue.base_url)
            return original(session, method, url, timeout, **kwargs)

        client._request = hijack
        result = client.login(creds())
        assert (result.status, result.posted) == ("ssl_error", False)
        assert good.credential_posts == 0 and rogue.requests == []


def test_plain_http_base_url_is_refused():
    with pytest.raises(ValueError):
        PortalClient("http://127.0.0.1:1")


def test_context_that_does_not_verify_is_refused():
    def lax():
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    with pytest.raises(ValueError):
        PortalClient("https://127.0.0.1:1", (lax,)).login(creds())


def test_session_can_only_reach_the_portal_origin():
    with FakePortal() as portal:
        with make_client(portal, FakeTime())._session() as session:
            assert session.trust_env is False
            for url in (portal.base_url.replace("https", "http"), "https://portal.invalid/", "https://127.0.0.1:1/"):
                with pytest.raises(requests.exceptions.InvalidSchema):
                    session.get(url)


def test_environment_proxy_and_ca_are_ignored(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "missing.pem")
    with FakePortal() as portal:
        assert make_client(portal, FakeTime()).login(creds()).status == "connected"


def test_http_on_the_tls_port_is_a_network_error():
    """A captive network answering plain http on 443 must never see the password."""
    received = []
    with socket.create_server(("127.0.0.1", 0)) as server:
        def serve():
            while True:
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                with conn:
                    received.append(conn.recv(4096))
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

        threading.Thread(target=serve, daemon=True).start()
        time = FakeTime()
        client = PortalClient(f"https://127.0.0.1:{server.getsockname()[1]}", None, time.clock, time.sleep)
        result = client.login(creds(), retries=2, peak_mode=False)
    assert (result.status, result.posted) == ("unreachable", False)
    assert received and all(creds().password.encode() not in data and b"HTTP" not in data for data in received)
