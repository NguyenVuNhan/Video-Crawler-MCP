"""Unit tests for the yt-dlp downloader."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yt_dlp

from travelvid.config import Settings
from travelvid.downloader import Downloader
from travelvid.errors import ExtractError
from travelvid.urls import NormalizedUrl


YT_URL = NormalizedUrl(
    url="https://www.youtube.com/watch?v=abc123XYZ_0",
    platform="youtube",
    key="0123456789abcdef",
)


def _make_settings(
    tmp_path: Path,
    *,
    cookies: bool = False,
    max_video_minutes: int = 15,
    max_download_height: int = 1080,
) -> Settings:
    data_dir = tmp_path / "data"
    config_dir = tmp_path / "config"
    data_dir.mkdir(parents=True, exist_ok=True)
    config_dir.mkdir(parents=True, exist_ok=True)
    if cookies:
        (config_dir / "cookies.txt").write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    return Settings(
        gemini_api_key="test-key",
        mcp_secret="s" * 24,
        public_base_url="https://example.com",
        allowed_hosts=["example.com"],
        data_dir=data_dir,
        config_dir=config_dir,
        max_video_minutes=max_video_minutes,
        max_download_height=max_download_height,
    )


class FakeYdl:
    """Fake yt-dlp context manager instance."""

    def __init__(self, factory: FakeYdlFactory, opts: dict[str, Any]) -> None:
        self._factory = factory
        self._opts = opts

    def __enter__(self) -> FakeYdl:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = False) -> dict[str, Any]:
        if download:
            self._factory.downloaded = True
            if self._factory.download_error is not None:
                raise yt_dlp.utils.DownloadError(self._factory.download_error)
            outtmpl = self._opts["outtmpl"]
            workdir = Path(outtmpl).parent
            if self._factory.write_partial_only:
                (workdir / "video.mp4.part").write_bytes(b"partial")
                (workdir / "video.mp4.ytdl").write_text("state", encoding="utf-8")
            elif self._factory.write_file:
                (workdir / "video.mp4").write_bytes(b"dummy-mp4")
            return self._factory.info
        if self._factory.probe_error is not None:
            raise yt_dlp.utils.DownloadError(self._factory.probe_error)
        return self._factory.info


class FakeYdlFactory:
    """Fake yt-dlp factory recording options and simulating extraction."""

    def __init__(
        self,
        *,
        info: dict[str, Any] | None = None,
        probe_error: str | None = None,
        download_error: str | None = None,
        write_file: bool = True,
        write_partial_only: bool = False,
    ) -> None:
        self.info: dict[str, Any] = info if info is not None else {
            "title": "Sample Video",
            "uploader": "creator",
            "description": "desc",
            "duration": 60.0,
        }
        self.probe_error = probe_error
        self.download_error = download_error
        self.write_file = write_file
        self.write_partial_only = write_partial_only
        self.opts_history: list[dict[str, Any]] = []
        self.downloaded = False

    def __call__(self, opts: dict[str, Any]) -> FakeYdl:
        self.opts_history.append(dict(opts))
        return FakeYdl(self, opts)


def test_download_returns_metadata(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    fake = FakeYdlFactory(
        info={
            "title": "Hà Nội 48h",
            "uploader": "u",
            "description": "d",
            "duration": 74.0,
        }
    )
    workdir = tmp_path / "work"
    workdir.mkdir()

    video = Downloader(settings, fake).download(YT_URL, workdir)

    assert (video.title, video.uploader, video.description, video.duration_s) == (
        "Hà Nội 48h",
        "u",
        "d",
        74.0,
    )
    assert video.path == workdir / "video.mp4"
    assert video.path.exists()


def test_format_caps_height(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, max_download_height=1080)
    fake = FakeYdlFactory()
    workdir = tmp_path / "work"
    workdir.mkdir()

    Downloader(settings, fake).download(YT_URL, workdir)

    assert len(fake.opts_history) == 2
    dl_opts = fake.opts_history[1]
    assert "height<=1080" in dl_opts["format"]
    assert dl_opts["merge_output_format"] == "mp4"
    assert dl_opts["quiet"] is True
    assert dl_opts["no_warnings"] is True
    assert dl_opts["noplaylist"] is True
    assert "cookiefile" not in dl_opts


def test_cookies_used_when_present(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, cookies=True)
    fake = FakeYdlFactory()
    workdir = tmp_path / "work"
    workdir.mkdir()

    Downloader(settings, fake).download(YT_URL, workdir)

    assert len(fake.opts_history) == 2
    assert fake.opts_history[0]["cookiefile"].endswith("cookies.txt")
    assert fake.opts_history[1]["cookiefile"].endswith("cookies.txt")


def test_too_long_rejected_before_download(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, max_video_minutes=15)
    fake = FakeYdlFactory(info={"title": "Long", "duration": 16 * 60})
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(ExtractError) as exc_info:
        Downloader(settings, fake).download(YT_URL, workdir)

    assert exc_info.value.code == "video_too_long"
    assert "15" in exc_info.value.message
    assert fake.downloaded is False


@pytest.mark.parametrize(
    ("url", "info", "expected_platform"),
    [
        (
            NormalizedUrl("https://www.tiktok.com/@user/photo/123", "tiktok", "k1"),
            {"title": "Slideshow", "duration": 10.0},
            "TikTok",
        ),
        (
            NormalizedUrl("https://www.tiktok.com/video/123", "tiktok", "k2"),
            {"_type": "playlist", "title": "Slideshow", "duration": 10.0},
            "TikTok",
        ),
        (
            NormalizedUrl("https://www.facebook.com/reel/123", "facebook", "k3"),
            {"formats": [{"vcodec": "none", "acodec": "mp4a"}], "duration": 10.0},
            "Facebook",
        ),
        (
            YT_URL,
            {"formats": [], "duration": 10.0},
            "YouTube",
        ),
    ],
)
def test_slideshow_rejected(
    tmp_path: Path,
    url: NormalizedUrl,
    info: dict[str, Any],
    expected_platform: str,
) -> None:
    settings = _make_settings(tmp_path)
    fake = FakeYdlFactory(info=info)
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(ExtractError) as exc_info:
        Downloader(settings, fake).download(url, workdir)

    assert exc_info.value.code == "unsupported_post_type"
    assert expected_platform in exc_info.value.message
    assert fake.downloaded is False


@pytest.mark.parametrize(
    ("platform", "msg", "code", "expected_label"),
    [
        (
            "facebook",
            "ERROR: [facebook] This video is only available for registered users. Use --cookies",
            "login_required",
            "Facebook",
        ),
        (
            "other",
            "ERROR: Unsupported URL: https://x",
            "unsupported_url",
            None,
        ),
        (
            "tiktok",
            "ERROR: [TikTok] Unable to extract webpage video data",
            "download_blocked",
            "TikTok",
        ),
        (
            "facebook",
            "ERROR: [facebook] Cannot parse data",
            "download_blocked",
            "Facebook",
        ),
        (
            "youtube",
            "ERROR: [youtube] Please sign in to confirm your age",
            "login_required",
            "YouTube",
        ),
        (
            "tiktok",
            "ERROR: [TikTok] This video is private",
            "login_required",
            "TikTok",
        ),
        (
            "other",
            "ERROR: Login required to view this media",
            "login_required",
            "The site",
        ),
    ],
)
def test_error_mapping(
    tmp_path: Path,
    platform: str,
    msg: str,
    code: str,
    expected_label: str | None,
) -> None:
    settings = _make_settings(tmp_path)
    fake = FakeYdlFactory(probe_error=msg)
    workdir = tmp_path / "work"
    workdir.mkdir()
    url = NormalizedUrl(url="https://example.com/v", platform=platform, key="k")  # type: ignore[arg-type]

    with pytest.raises(ExtractError) as exc_info:
        Downloader(settings, fake).download(url, workdir)

    assert exc_info.value.code == code
    assert exc_info.value.message[0].isupper()
    if expected_label is not None:
        assert expected_label in exc_info.value.message


def test_missing_or_partial_file_raises_download_blocked(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    fake = FakeYdlFactory(write_partial_only=True)
    workdir = tmp_path / "work"
    workdir.mkdir()

    with pytest.raises(ExtractError) as exc_info:
        Downloader(settings, fake).download(YT_URL, workdir)

    assert exc_info.value.code == "download_blocked"
    assert "YouTube" in exc_info.value.message
