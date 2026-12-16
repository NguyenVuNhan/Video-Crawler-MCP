"""End-to-end video extraction pipeline with caching, deduplication, and per-key locking."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
import unicodedata
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import numpy as np

from travelvid import frames
from travelvid.analyzer import Analyzer
from travelvid.config import Settings
from travelvid.downloader import DownloadedVideo
from travelvid.errors import ExtractError
from travelvid.maps import MapsVerifier
from travelvid.models import (
    AnalyzedPlace,
    Confidence,
    ExtractionResult,
    Frame,
    Place,
    VideoInfo,
)
from travelvid.store import ResultStore
from travelvid.urls import NormalizedUrl, normalize_url

_NOT_FOUND_MESSAGE = "I haven't processed this video yet; extract it first."
_NO_PLACES_WARNING = "No specific places were identified in this video."
_CONFIDENCE_RANK: dict[Confidence, int] = {"low": 0, "medium": 1, "high": 2}


class DownloaderLike(Protocol):
    """Protocol for video downloaders used by Pipeline."""

    def download(self, url: NormalizedUrl, workdir: Path) -> DownloadedVideo: ...


def _normalize_place_name(name: str) -> str:
    """Normalize a place name with NFC, casefold, and collapsed whitespace."""
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def _clamp_frames_per_place(value: int | None, default: int) -> int:
    """Resolve frames_per_place against default and clamp to 1..5."""
    n = default if value is None else value
    return max(1, min(5, n))


def _merge_places(raw_places: list[AnalyzedPlace]) -> list[AnalyzedPlace]:
    """Merge duplicate places by normalized name while preserving first-occurrence fields."""
    merged_by_key: dict[str, AnalyzedPlace] = {}
    order: list[str] = []

    for place in raw_places:
        key = _normalize_place_name(place.name)
        if key not in merged_by_key:
            merged_by_key[key] = place.model_copy(
                update={
                    "tips": list(dict.fromkeys(place.tips)),
                    "moments": sorted(set(place.moments)),
                }
            )
            order.append(key)
            continue

        existing = merged_by_key[key]
        combined_tips = list(dict.fromkeys([*existing.tips, *place.tips]))
        combined_moments = sorted({*existing.moments, *place.moments})
        higher_confidence = (
            place.confidence
            if _CONFIDENCE_RANK[place.confidence] > _CONFIDENCE_RANK[existing.confidence]
            else existing.confidence
        )
        merged_by_key[key] = existing.model_copy(
            update={
                "tips": combined_tips,
                "moments": combined_moments,
                "confidence": higher_confidence,
            }
        )

    return [merged_by_key[k] for k in order]


class Pipeline:
    """Orchestrates URL normalization, download, analysis, frame selection, Maps check, and caching."""

    def __init__(
        self,
        settings: Settings,
        store: ResultStore,
        downloader: DownloaderLike,
        analyzer: Analyzer,
        maps: MapsVerifier,
        normalize: Callable[[str], NormalizedUrl] = normalize_url,
        workroot: Path | None = None,
    ) -> None:
        self.store = store
        self._settings = settings
        self._downloader = downloader
        self._analyzer = analyzer
        self._maps = maps
        self._normalize = normalize
        self._workroot = workroot
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock_for(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def frame_url(self, key: str, name: str) -> str:
        """Build the public HTTPS URL for a saved frame."""
        return f"{self._settings.public_base_url}/mcp/{self._settings.mcp_secret}/frames/{key}/{name}"

    def _pick_place_frames(
        self,
        key: str,
        place_idx: int,
        analyzed: AnalyzedPlace,
        video: DownloadedVideo,
        max_frames: int,
    ) -> list[Frame]:
        """Select and save up to `max_frames` sharp, non-duplicate frames for a place."""
        saved_frames: list[Frame] = []
        kept_images: list[np.ndarray] = []

        for t in analyzed.moments:
            if len(saved_frames) >= max_frames:
                break
            picked = frames.pick_best_frame(
                video.path,
                t,
                self._settings.frame_window_s,
                video.duration_s,
            )
            if picked is None:
                continue
            if any(frames.is_duplicate(picked.image, img) for img in kept_images):
                continue

            frame_idx = len(saved_frames)
            name = f"{place_idx}_{frame_idx}.jpg"
            path = self.store.frames_dir(key) / name
            frames.save_jpeg(picked.image, path, self._settings.jpeg_quality)

            kept_images.append(picked.image)
            saved_frames.append(
                Frame(
                    t=picked.t,
                    url=self.frame_url(key, name),
                    path=str(path),
                    quality_warning=picked.quality_warning,
                )
            )

        return saved_frames

    async def _fill_maps(
        self,
        places: list[Place],
        *,
        retry_errors: bool,
    ) -> tuple[list[Place], bool]:
        """Run Maps verification for places lacking MapsInfo (and optionally error entries)."""
        updated: list[Place] = []
        changed = False
        for place in places:
            needs_check = place.maps is None or (
                retry_errors and place.maps.status == "error"
            )
            if needs_check:
                info = await asyncio.to_thread(
                    self._maps.verify,
                    place.name,
                    place.location_hint,
                    place.category,
                )
                updated.append(place.model_copy(update={"maps": info}))
                changed = True
            else:
                updated.append(place)
        return updated, changed

    async def extract(
        self,
        url: str,
        language: str = "en",
        verify_on_maps: bool | None = None,
        frames_per_place: int | None = None,
    ) -> ExtractionResult:
        """Extract places, tips, and screenshots for `url`, using the cache when available."""
        normalized = await asyncio.to_thread(self._normalize, url)
        do_maps = (
            self._settings.maps_check_default
            if verify_on_maps is None
            else verify_on_maps
        )
        max_frames = _clamp_frames_per_place(
            frames_per_place,
            self._settings.default_frames_per_place,
        )

        cached = await asyncio.to_thread(self.store.get, normalized.key)
        if cached is not None and not (
            do_maps and any(p.maps is None for p in cached.places)
        ):
            return cached

        async with self._lock_for(normalized.key):
            cached = await asyncio.to_thread(self.store.get, normalized.key)
            if cached is not None:
                if do_maps and any(p.maps is None for p in cached.places):
                    updated_places, changed = await self._fill_maps(
                        cached.places,
                        retry_errors=False,
                    )
                    if changed:
                        cached = cached.model_copy(update={"places": updated_places})
                        await asyncio.to_thread(self.store.put, normalized.key, cached)
                return cached

            if self._workroot is not None:
                Path(self._workroot).mkdir(parents=True, exist_ok=True)
            workdir = Path(tempfile.mkdtemp(dir=self._workroot))
            try:
                video = await asyncio.to_thread(
                    self._downloader.download,
                    normalized,
                    workdir,
                )
                analysis = await asyncio.to_thread(
                    self._analyzer.analyze,
                    video,
                    language,
                )
                merged = _merge_places(analysis.places)

                places: list[Place] = []
                warnings: list[str] = []
                for place_idx, analyzed in enumerate(merged):
                    place_frames = await asyncio.to_thread(
                        self._pick_place_frames,
                        normalized.key,
                        place_idx,
                        analyzed,
                        video,
                        max_frames,
                    )
                    if not place_frames:
                        warnings.append(f"No usable screenshot for '{analyzed.name}'.")
                    places.append(
                        Place(
                            name=analyzed.name,
                            name_evidence=analyzed.name_evidence,
                            confidence=analyzed.confidence,
                            uncertainty_note=analyzed.uncertainty_note,
                            category=analyzed.category,
                            location_hint=analyzed.location_hint,
                            tips=analyzed.tips,
                            frames=place_frames,
                            maps=None,
                        )
                    )

                if not places:
                    warnings.append(_NO_PLACES_WARNING)

                if do_maps and places:
                    places, _ = await self._fill_maps(places, retry_errors=False)

                result = ExtractionResult(
                    video=VideoInfo(
                        url=normalized.url,
                        platform=normalized.platform,
                        title=video.title,
                        uploader=video.uploader,
                        duration_s=video.duration_s,
                    ),
                    places=places,
                    general_tips=list(analysis.general_tips),
                    warnings=warnings,
                    language=language,
                    created_at=datetime.now(timezone.utc),
                )
                await asyncio.to_thread(self.store.put, normalized.key, result)
                return result
            finally:
                shutil.rmtree(workdir, ignore_errors=True)

    async def verify_maps(self, url: str) -> ExtractionResult:
        """Run Maps verification on a cached result for places missing MapsInfo or with errors."""
        normalized = await asyncio.to_thread(self._normalize, url)
        async with self._lock_for(normalized.key):
            cached = await asyncio.to_thread(self.store.get, normalized.key)
            if cached is None:
                raise ExtractError("not_found", _NOT_FOUND_MESSAGE)

            updated_places, changed = await self._fill_maps(
                cached.places,
                retry_errors=True,
            )
            if changed:
                cached = cached.model_copy(update={"places": updated_places})
                await asyncio.to_thread(self.store.put, normalized.key, cached)
            return cached

    async def get(self, url: str) -> ExtractionResult:
        """Return the cached extraction result for `url`, or raise `ExtractError('not_found')`."""
        normalized = await asyncio.to_thread(self._normalize, url)
        cached = await asyncio.to_thread(self.store.get, normalized.key)
        if cached is None:
            raise ExtractError("not_found", _NOT_FOUND_MESSAGE)
        return cached
