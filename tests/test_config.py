"""Tests for travelvid.config."""

from pathlib import Path

from pydantic import ValidationError
import pytest

from travelvid.config import load_settings

MIN_ENV = {
    "GEMINI_API_KEY": "test-api-key",
    "MCP_SECRET": "a" * 24,
    "PUBLIC_BASE_URL": "https://example.diskstation.me:8443",
    "ALLOWED_HOSTS": "example.diskstation.me, example.diskstation.me:*",
}


def without(env: dict[str, str], key: str) -> dict[str, str]:
    return {k: v for k, v in env.items() if k != key}


def test_defaults_applied():
    s = load_settings(MIN_ENV)
    assert (
        s.maps_check_default,
        s.max_video_minutes,
        s.default_frames_per_place,
        s.frame_window_s,
        s.max_download_height,
        s.inline_image_max_edge,
        s.jpeg_quality,
        s.frame_retention_days,
    ) == (False, 15, 3, 1.5, 1080, 1024, 90, 0)
    assert s.gemini_model == "gemini-3.8-flash"
    assert s.gemini_fallback_model == "gemini-3.5-flash-lite"
    assert s.data_dir == Path("/data")
    assert s.config_dir == Path("/config")
    assert s.port == 8080


def test_missing_api_key_raises():
    with pytest.raises(ValueError):
        load_settings(without(MIN_ENV, "GEMINI_API_KEY"))


@pytest.mark.parametrize("key", ["MCP_SECRET", "PUBLIC_BASE_URL", "ALLOWED_HOSTS"])
def test_missing_other_required_keys_raise(key: str):
    with pytest.raises(ValueError):
        load_settings(without(MIN_ENV, key))


def test_short_secret_rejected():
    with pytest.raises(ValueError):
        load_settings({**MIN_ENV, "MCP_SECRET": "short"})


@pytest.mark.parametrize("value", ["0", "6", "-1"])
def test_frames_per_place_out_of_range_rejected(value: str):
    with pytest.raises(ValueError):
        load_settings({**MIN_ENV, "DEFAULT_FRAMES_PER_PLACE": value})


def test_allowed_hosts_split():
    s = load_settings(
        {**MIN_ENV, "ALLOWED_HOSTS": "a.diskstation.me, a.diskstation.me:*"}
    )
    assert s.allowed_hosts == ["a.diskstation.me", "a.diskstation.me:*"]


def test_trailing_slash_stripped():
    s = load_settings(
        {**MIN_ENV, "PUBLIC_BASE_URL": "https://a.diskstation.me:8443/"}
    )
    assert s.public_base_url == "https://a.diskstation.me:8443"


def test_cookies_path(tmp_path: Path):
    s = load_settings({**MIN_ENV, "CONFIG_DIR": str(tmp_path)})
    assert s.cookies_path is None

    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    assert s.cookies_path == cookies


def test_settings_is_frozen():
    s = load_settings(MIN_ENV)
    with pytest.raises(ValidationError):
        s.port = 9000  # type: ignore[misc]
