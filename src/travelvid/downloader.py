"""Video download via yt-dlp."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yt_dlp

from travelvid.config import Settings
from travelvid.errors import ExtractError
from travelvid.urls import NormalizedUrl


@dataclass(frozen=True)
class DownloadedVideo:
    path: Path
    title: str | None
    uploader: str | None
    description: str | None
    duration_s: float | None


_PLATFORM_LABELS: dict[str, str] = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "facebook": "Facebook",
}
_LOGIN_MARKERS: tuple[str, ...] = (
    "login",
    "sign in",
    "cookies",
    "private",
    "registered users",
)


def _platform_label(platform: str) -> str:
    return _PLATFORM_LABELS.get(platform, "The site")


def _is_slideshow(info: dict[str, Any], url: NormalizedUrl) -> bool:
    if "/photo/" in url.url or info.get("_type") == "playlist":
        return True
    formats = info.get("formats")
    if formats is not None:
        return not any(
            isinstance(fmt, dict) and fmt.get("vcodec") != "none"
            for fmt in formats
        )
    return False


def _map_download_error(exc: Exception, platform: str) -> ExtractError:
    msg = str(exc).lower()
    label = _platform_label(platform)
    if any(marker in msg for marker in _LOGIN_MARKERS):
        return ExtractError(
            "login_required",
            f"{label} wants a login for this video; export fresh cookies to /config/cookies.txt.",
        )
    if "unsupported url" in msg:
        return ExtractError(
            "unsupported_url",
            "This link isn't a supported video site.",
        )
    return ExtractError(
        "download_blocked",
        f"{label} blocked the download. Restart the container to update the downloader, or refresh cookies.",
    )


class Downloader:
    """Download travel videos using yt-dlp with metadata pre-checks and error mapping."""

    def __init__(
        self,
        settings: Settings,
        ydl_factory: Callable[[dict[str, Any]], Any] = yt_dlp.YoutubeDL,
    ) -> None:
        self._settings = settings
        self._ydl_factory = ydl_factory

    def _base_opts(self) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        }
        if self._settings.cookies_path is not None:
            opts["cookiefile"] = str(self._settings.cookies_path)
        return opts

    def download(self, url: NormalizedUrl, workdir: Path) -> DownloadedVideo:
        """Probe metadata, validate post type and duration, then download the video."""
        base_opts = self._base_opts()
        try:
            with self._ydl_factory(base_opts) as ydl:
                info = ydl.extract_info(url.url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            raise _map_download_error(exc, url.platform) from exc

        label = _platform_label(url.platform)
        if not isinstance(info, dict):
            raise ExtractError(
                "download_blocked",
                f"{label} blocked the download. Restart the container to update the downloader, or refresh cookies.",
            )

        if _is_slideshow(info, url):
            raise ExtractError(
                "unsupported_post_type",
                f"This {label} post is a photo slideshow; only videos are supported for now.",
            )

        duration = info.get("duration")
        if duration is not None and duration > self._settings.max_video_minutes * 60:
            raise ExtractError(
                "video_too_long",
                f"This video is longer than {self._settings.max_video_minutes} minutes; only short clips are supported.",
            )

        h = self._settings.max_download_height
        dl_opts: dict[str, Any] = {
            **base_opts,
            "format": f"bv*[height<={h}]+ba/b[height<={h}]/b",
            "merge_output_format": "mp4",
            "outtmpl": str(workdir / "video.%(ext)s"),
        }
        try:
            with self._ydl_factory(dl_opts) as ydl:
                ydl.extract_info(url.url, download=True)
        except yt_dlp.utils.DownloadError as exc:
            raise _map_download_error(exc, url.platform) from exc

        candidates = sorted(
            p
            for p in workdir.glob("video.*")
            if p.is_file() and not p.name.endswith((".part", ".ytdl"))
        )
        if not candidates:
            raise ExtractError(
                "download_blocked",
                f"{label} blocked the download. Restart the container to update the downloader, or refresh cookies.",
            )

        return DownloadedVideo(
            path=candidates[0],
            title=info.get("title"),
            uploader=info.get("uploader"),
            description=info.get("description"),
            duration_s=float(duration) if duration is not None else None,
        )
