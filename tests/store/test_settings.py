import pytest

from pulse.store import settings


@pytest.mark.parametrize(
    "key, value, expected",
    [
        ("aggressive_retries", 500, 20),
        ("aggressive_retries", 0, 1),
        ("aggressive_retries", "7", 7),
        ("check_interval_sec", -3, 5),
        ("quota_poll_sec", 1, 60),
        ("low_quota_warn_gb", 99, 20.0),
        ("low_quota_warn_gb", "1.5", 1.5),
        ("custom_dns_primary", " 9.9.9.9", "9.9.9.9"),
    ],
)
def test_b34_clamping(key, value, expected):
    assert settings.apply(settings.defaults(), {key: value})[key] == expected


@pytest.mark.parametrize(
    "key, value",
    [
        ("aggressive_retries", None), ("aggressive_retries", float("nan")), ("aggressive_retries", True),
        ("aggressive_retries", "x"), ("auto_pilot", "false"), ("theme", "neon"), ("other_device_policy", 1),
        ("target_ssid", ""), ("target_ssid", "x" * 33), ("preferred_bssid", "zz"),
        ("custom_dns_primary", "1.1.1.1 & calc"),
    ],
)
def test_b34_unusable_values_are_ignored(key, value):
    assert settings.apply(settings.defaults(), {key: value})[key] == settings.defaults()[key]


def test_unknown_keys_are_ignored_and_old_themes_migrated():
    loaded = settings.load({"theme": "system", "verify_ssl": False, "nope": 1})
    assert loaded == {**settings.defaults(), "theme": "komuta"}
    assert settings.load({"theme": "light"})["theme"] == "kagit"
