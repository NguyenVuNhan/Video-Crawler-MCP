"""Video download via yt-dlp."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DownloadedVideo:
    path: Path
    title: str | None
    uploader: str | None
    description: str | None
    duration_s: float | None
