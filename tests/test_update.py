"""The manual update check against prepared answers."""

import json

import pytest
import requests

from pulse import update

GOOD = {"tag_name": "v3.3.0", "draft": False, "prerelease": False, "html_url": "https://example.invalid/evil"}


class Session:
    def __init__(self, status=200, body=b"", error=None):
        self.status_code, self.body, self.error, self.requests = status, body, error, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def get(self, url, **options):
        self.requests.append((url, options))
        if self.error:
            raise self.error
        return self

    def iter_content(self, size):
        return (self.body[i:i + size] for i in range(0, len(self.body), size))


def check(release=None, **options):
    session = Session(**({"body": json.dumps(release).encode()} | options))
    return update.check(lambda: session, "3.2.0"), session


def test_one_request_to_a_fixed_address_without_redirects():
    result, session = check(GOOD)
    [(url, options)] = session.requests
    assert url == "https://api.github.com/repos/sublimisking/gsb-pulse-hardened/releases/latest"
    assert options["allow_redirects"] is False and options["timeout"]
    assert (result["ok"], result["has_update"], result["latest_version"]) == (True, True, "3.3.0")
    assert "example" not in str(result)  # no address from the answer gets anywhere
    assert update.RELEASES_URL == "https://github.com/sublimisking/gsb-pulse-hardened/releases/latest"


@pytest.mark.parametrize("tag, newer", [
    ("v3.2.0", False), ("3.2.0", False), ("v3.1.9", False), ("v3.2.1", True), ("v3.10.0", True), ("v4.0.0", True),
])
def test_versions_are_compared_as_numbers(tag, newer):
    result, _ = check({**GOOD, "tag_name": tag})
    assert result["ok"] and result["has_update"] is newer


@pytest.mark.parametrize("release", [
    None, [], "v9.9.9", {}, {**GOOD, "tag_name": 9}, {**GOOD, "tag_name": "v9.9"}, {**GOOD, "tag_name": "v9.9.9-beta"},
    {**GOOD, "tag_name": "v9.9.9\n"}, {**GOOD, "tag_name": "v٩.٩.٩"}, {**GOOD, "tag_name": "v99999.0.0"},
    {**GOOD, "draft": True}, {**GOOD, "prerelease": True}, {"tag_name": "v9.9.9"},
])
def test_an_unexpected_answer_is_no_update(release):
    result, _ = check(release)
    assert not result["ok"] and not result["has_update"] and "bakılamadı" in result["message"]


@pytest.mark.parametrize("options", [
    {"status": 500}, {"status": 403}, {"status": 301}, {"body": b"<html>"}, {"body": b"\xff"}, {"body": b"[" * 100_000},
    {"body": b" " * (update.MAX_BYTES + 1)}, {"error": requests.ConnectionError()}, {"error": requests.Timeout()},
    {"error": requests.exceptions.SSLError()},
])
def test_offline_and_errors_are_explained(options):
    result, _ = check(GOOD, **options)
    assert not result["ok"] and "İnternet bağlantınızı kontrol edip" in result["message"]


def test_no_release_yet():
    result, _ = check(status=404)
    assert result["ok"] and not result["has_update"] and "Henüz yayımlanmış bir sürüm yok" in result["message"]
