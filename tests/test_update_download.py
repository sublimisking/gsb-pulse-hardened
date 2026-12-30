"""Download and signature of the in-app update, with a throwaway key."""

import hashlib
import json

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
import pytest

from pulse import update

KEY = rsa.generate_private_key(public_exponent=65537, key_size=3072)
BODY = b"MZ new installer"


def sign(version, body):
    message = update.signed_message(version, hashlib.sha256(body).hexdigest())
    return KEY.sign(message, padding.PKCS1v15(), hashes.SHA256())


class Response:
    def __init__(self, url, body, status=200):
        self.url, self.body, self.status_code = url, body, status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, size):
        return iter([self.body])


class Session(Response):
    def __init__(self, signature, body=BODY, tag="v3.3.0"):
        self.files = {".sig": signature, ".exe": body}
        self.release = json.dumps({"tag_name": tag, "draft": False, "prerelease": False}).encode()
        self.urls = []

    def get(self, url, **_):
        self.urls.append(url)
        return Response(url, self.release if url == update.API_URL else self.files[url[-4:]])


@pytest.fixture(autouse=True)
def test_key(monkeypatch):
    monkeypatch.setattr(update, "PUBLIC_KEY", KEY.public_key().public_numbers().n)


def download(folder, session):
    return update.download(folder, lambda: session, "3.2.0")


def test_a_signed_installer_is_saved(tmp_path):
    session = Session(sign("3.3.0", BODY))
    result = download(tmp_path, session)
    assert result["ok"] and (tmp_path / update.INSTALLER).read_bytes() == BODY
    base = "https://github.com/sublimisking/gsb-pulse-hardened/releases/download/v3.3.0/GSB-Pulse-Hardened-Setup.exe"
    assert session.urls[1:] == [base + ".sig", base]


@pytest.mark.parametrize("signature", [
    b"", b"x" * 384, sign("3.3.0", b"another file"), sign("3.2.9", BODY),  # the last one: an older release renamed
])
def test_anything_else_is_not_saved(tmp_path, signature):
    result = download(tmp_path, Session(signature))
    assert not result["ok"] and not result["path"] and not (tmp_path / update.INSTALLER).exists()


def test_no_download_without_a_newer_version(tmp_path):
    session = Session(b"", tag="v3.2.0")
    assert not download(tmp_path, session)["ok"] and session.urls == [update.API_URL]


def test_the_built_in_key_is_a_3072_bit_key(monkeypatch):
    monkeypatch.undo()
    assert update.PUBLIC_KEY.bit_length() == 3072
