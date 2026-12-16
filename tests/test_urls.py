"""Unit tests for URL normalization and short-link resolution."""

from __future__ import annotations

from urllib.error import URLError

import pytest

from travelvid.errors import ExtractError
from travelvid.urls import normalize_url, resolve_redirect


def fail_if_called(url: str) -> str:
    raise AssertionError(f"resolve should not have been called for {url}")


@pytest.mark.parametrize(
    "raw",
    [
        "https://youtu.be/abc123XYZ_0?si=zz",
        "https://www.youtube.com/watch?v=abc123XYZ_0&t=30s",
        "https://youtube.com/shorts/abc123XYZ_0?feature=share",
        "https://m.youtube.com/watch?v=abc123XYZ_0",
    ],
)
def test_youtube_forms_share_key(raw: str) -> None:
    canonical = normalize_url(
        "https://www.youtube.com/watch?v=abc123XYZ_0",
        resolve=fail_if_called,
    )
    normalized = normalize_url(raw, resolve=fail_if_called)
    assert normalized.platform == "youtube"
    assert normalized.url == "https://www.youtube.com/watch?v=abc123XYZ_0"
    assert normalized.key == canonical.key


@pytest.mark.parametrize("short_host", ["vt.tiktok.com", "vm.tiktok.com"])
def test_tiktok_short_link_resolved(short_host: str) -> None:
    resolved_target = "https://www.tiktok.com/@user/video/7412345678901234567?_r=1"
    normalized = normalize_url(
        f"https://{short_host}/ZSabc/",
        resolve=lambda u: resolved_target,
    )
    full = normalize_url(
        "https://www.tiktok.com/@other/video/7412345678901234567",
        resolve=fail_if_called,
    )
    assert normalized.platform == "tiktok"
    assert normalized.url == "https://www.tiktok.com/video/7412345678901234567"
    assert normalized.key == full.key


def test_facebook_reel_and_fbwatch_share_key() -> None:
    fbwatch = normalize_url(
        "https://fb.watch/xyz/",
        resolve=lambda u: "https://www.facebook.com/reel/123456789",
    )
    reel = normalize_url(
        "https://www.facebook.com/reel/123456789?mibextid=abc",
        resolve=fail_if_called,
    )
    videos = normalize_url(
        "https://www.facebook.com/videos/123456789",
        resolve=fail_if_called,
    )
    watch = normalize_url(
        "https://www.facebook.com/watch/?v=123456789",
        resolve=fail_if_called,
    )
    assert fbwatch.platform == "facebook"
    assert fbwatch.key == reel.key == videos.key == watch.key


def test_tracking_params_stripped_for_other() -> None:
    stripped = normalize_url("https://vimeo.com/1?utm_source=x", resolve=fail_if_called)
    assert stripped.platform == "other"
    assert stripped.url == "https://vimeo.com/1"

    kept = normalize_url(
        "https://vimeo.com/1?utm_campaign=y&lang=vi&fbclid=123",
        resolve=fail_if_called,
    )
    assert kept.url == "https://vimeo.com/1?lang=vi"


@pytest.mark.parametrize(
    "raw",
    ["", "not a url", "ftp://x.com/a", "javascript:alert(1)"],
)
def test_invalid_rejected(raw: str) -> None:
    with pytest.raises(ExtractError) as exc_info:
        normalize_url(raw, resolve=fail_if_called)
    assert exc_info.value.code == "invalid_url"
    assert exc_info.value.message == "That doesn't look like a video link."


def test_resolve_redirect_failure_returns_input_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_urlopen(*args: object, **kwargs: object) -> object:
        raise URLError("network down")

    monkeypatch.setattr("travelvid.urls.urlopen", failing_urlopen)
    url = "https://vt.tiktok.com/ZSabc/"
    assert resolve_redirect(url) == url
