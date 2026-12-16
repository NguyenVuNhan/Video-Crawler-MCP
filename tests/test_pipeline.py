from __future__ import annotations

import asyncio
import time
import unicodedata
from datetime import timezone
from pathlib import Path

import pytest

from travelvid.config import Settings
from travelvid.downloader import DownloadedVideo
from travelvid.errors import ExtractError
from travelvid.models import (
    AnalyzedPlace,
    Category,
    Confidence,
    Evidence,
    MapsInfo,
    MapsStatus,
    VideoAnalysis,
)
from travelvid.pipeline import Pipeline
from travelvid.store import ResultStore
from travelvid.urls import NormalizedUrl

BASE = "https://nas.example.com:8443"
SECRET = "s" * 24
KEY = "0123456789abcdef"
URL = "https://youtu.be/abc123XYZ_0"
SAME_VIDEO_OTHER_FORM = "https://www.youtube.com/shorts/abc123XYZ_0?si=1"
CANONICAL_URL = "https://www.youtube.com/watch?v=abc123XYZ_0"

_URL_MAP: dict[str, NormalizedUrl] = {
    URL: NormalizedUrl(url=CANONICAL_URL, platform="youtube", key=KEY),
    SAME_VIDEO_OTHER_FORM: NormalizedUrl(
        url=CANONICAL_URL, platform="youtube", key=KEY
    ),
}
fake_normalize = lambda u: _URL_MAP[u]  # noqa: E731


def make_settings(tmp_path: Path, *, maps_check_default: bool = False) -> Settings:
    return Settings(
        gemini_api_key="test-key",
        mcp_secret=SECRET,
        public_base_url=BASE,
        allowed_hosts=["nas.example.com:8443"],
        data_dir=tmp_path / "data",
        config_dir=tmp_path / "config",
        maps_check_default=maps_check_default,
    )


def make_place(
    name: str = "Bánh Mì Huỳnh Hoa",
    *,
    name_evidence: Evidence = "both",
    confidence: Confidence = "high",
    uncertainty_note: str | None = None,
    category: Category = "food",
    location_hint: str | None = "Q1, HCMC",
    tips: list[str] | None = None,
    moments: list[float] | None = None,
) -> AnalyzedPlace:
    return AnalyzedPlace(
        name=name,
        name_evidence=name_evidence,
        confidence=confidence,
        uncertainty_note=uncertainty_note,
        category=category,
        location_hint=location_hint,
        tips=["Get the special"] if tips is None else tips,
        moments=[1.0, 5.5, 6.5, 7.5, 8.5, 9.5] if moments is None else moments,
    )


class FakeDownloader:
    def __init__(
        self,
        video_path: Path,
        *,
        delay_s: float = 0.0,
        raises: Exception | None = None,
    ) -> None:
        self.video_path = video_path
        self.delay_s = delay_s
        self.raises = raises
        self.calls = 0

    def download(self, url: NormalizedUrl, workdir: Path) -> DownloadedVideo:
        self.calls += 1
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        if self.raises is not None:
            raise self.raises
        return DownloadedVideo(
            path=self.video_path,
            title="Saigon Food Tour",
            uploader="foodie",
            description="Street food highlights",
            duration_s=10.0,
        )


class FakeAnalyzer:
    def __init__(
        self,
        analysis: VideoAnalysis,
        *,
        raises: Exception | None = None,
    ) -> None:
        self.analysis = analysis
        self.raises = raises
        self.calls = 0
        self.last_language: str | None = None

    def analyze(self, video: DownloadedVideo, language: str) -> VideoAnalysis:
        self.calls += 1
        self.last_language = language
        if self.raises is not None:
            raise self.raises
        return self.analysis


class FakeMapsVerifier:
    def __init__(
        self,
        *,
        status: MapsStatus = "verified",
        statuses_by_name: dict[str, MapsStatus] | None = None,
    ) -> None:
        self.status: MapsStatus = status
        self.statuses_by_name = statuses_by_name or {}
        self.calls = 0
        self.verified_names: list[str] = []

    def verify(self, name: str, location_hint: str | None, category: str) -> MapsInfo:
        self.calls += 1
        self.verified_names.append(name)
        status = self.statuses_by_name.get(name, self.status)
        return MapsInfo(status=status, canonical_name=name)


def make_pipeline(
    tmp_path: Path,
    video_path: Path,
    *,
    analysis: VideoAnalysis | None = None,
    maps_check_default: bool = False,
    download_delay_s: float = 0.0,
    download_raises: Exception | None = None,
    analyze_raises: Exception | None = None,
    maps_verifier: FakeMapsVerifier | None = None,
) -> tuple[Pipeline, FakeDownloader, FakeAnalyzer, FakeMapsVerifier, Path]:
    settings = make_settings(tmp_path, maps_check_default=maps_check_default)
    store = ResultStore(settings.data_dir)
    downloader = FakeDownloader(
        video_path,
        delay_s=download_delay_s,
        raises=download_raises,
    )
    analyzer = FakeAnalyzer(
        analysis if analysis is not None else VideoAnalysis(places=[make_place()]),
        raises=analyze_raises,
    )
    maps = maps_verifier if maps_verifier is not None else FakeMapsVerifier()
    workroot = tmp_path / "work"
    workroot.mkdir(parents=True, exist_ok=True)
    pipeline = Pipeline(
        settings=settings,
        store=store,
        downloader=downloader,
        analyzer=analyzer,
        maps=maps,
        normalize=fake_normalize,
        workroot=workroot,
    )
    return pipeline, downloader, analyzer, maps, workroot


async def test_end_to_end_with_fakes(tmp_path: Path, video: Path) -> None:
    p, _, analyzer, maps, _ = make_pipeline(tmp_path, video)
    r = await p.extract(URL, "vi")

    assert analyzer.last_language == "vi"
    assert r.language == "vi"
    assert r.video.platform == "youtube"
    assert r.video.url == CANONICAL_URL
    assert r.created_at.tzinfo == timezone.utc
    assert len(r.places) == 1
    assert r.places[0].name == "Bánh Mì Huỳnh Hoa"
    assert 1 <= len(r.places[0].frames) <= 3
    first_frame = r.places[0].frames[0]
    assert first_frame.url.startswith(f"{BASE}/mcp/{SECRET}/frames/{KEY}/")
    assert Path(first_frame.path).is_file()
    assert r.places[0].maps is None
    assert maps.calls == 0


async def test_cache_hit_skips_work(tmp_path: Path, video: Path) -> None:
    p, downloader, analyzer, _, _ = make_pipeline(tmp_path, video)
    first = await p.extract(URL)
    second = await p.extract(SAME_VIDEO_OTHER_FORM)

    assert first == second
    assert downloader.calls == 1
    assert analyzer.calls == 1


async def test_cache_hit_with_verify_on_maps_fills_missing_maps(
    tmp_path: Path, video: Path
) -> None:
    p, downloader, analyzer, maps, _ = make_pipeline(tmp_path, video)
    await p.extract(URL)
    assert maps.calls == 0

    second = await p.extract(SAME_VIDEO_OTHER_FORM, verify_on_maps=True)
    assert downloader.calls == 1
    assert analyzer.calls == 1
    assert maps.calls == 1
    assert second.places[0].maps is not None
    assert second.places[0].maps.status == "verified"
    cached = p.store.get(KEY)
    assert cached is not None and cached.places[0].maps is not None


async def test_concurrent_same_url_processed_once(tmp_path: Path, video: Path) -> None:
    p, downloader, analyzer, _, _ = make_pipeline(
        tmp_path, video, download_delay_s=0.05
    )
    a, b = await asyncio.gather(p.extract(URL), p.extract(URL))

    assert a == b
    assert downloader.calls == 1
    assert analyzer.calls == 1


async def test_workdir_removed_on_success_and_failure(
    tmp_path: Path, video: Path
) -> None:
    p_ok, _, _, _, workroot_ok = make_pipeline(tmp_path / "ok", video)
    await p_ok.extract(URL)
    assert not any(workroot_ok.iterdir())

    p_dl_fail, _, _, _, workroot_dl = make_pipeline(
        tmp_path / "dl_fail",
        video,
        download_raises=ExtractError("download_blocked", "TikTok blocked the download."),
    )
    with pytest.raises(ExtractError):
        await p_dl_fail.extract(URL)
    assert not any(workroot_dl.iterdir())

    p_an_fail, _, _, _, workroot_an = make_pipeline(
        tmp_path / "an_fail",
        video,
        analyze_raises=ExtractError("gemini_failed", "Gemini failed."),
    )
    with pytest.raises(ExtractError):
        await p_an_fail.extract(URL)
    assert not any(workroot_an.iterdir())


async def test_no_places_warns(tmp_path: Path, video: Path) -> None:
    p, _, _, _, _ = make_pipeline(
        tmp_path,
        video,
        analysis=VideoAnalysis(places=[], general_tips=["Go early"]),
    )
    r = await p.extract(URL)

    assert r.places == []
    assert r.general_tips == ["Go early"]
    assert r.warnings == ["No specific places were identified in this video."]


async def test_bad_moments_give_empty_frames_and_warning(
    tmp_path: Path, video: Path
) -> None:
    p, _, _, _, _ = make_pipeline(
        tmp_path,
        video,
        analysis=VideoAnalysis(
            places=[
                make_place("Quán A", moments=[-3.0, 999.0]),
                make_place("Quán B", moments=[]),
            ]
        ),
    )
    r = await p.extract(URL)

    assert r.places[0].frames == []
    assert r.places[1].frames == []
    assert "No usable screenshot for 'Quán A'." in r.warnings
    assert "No usable screenshot for 'Quán B'." in r.warnings


async def test_duplicate_places_merged(tmp_path: Path, video: Path) -> None:
    p, _, _, _, _ = make_pipeline(
        tmp_path,
        video,
        analysis=VideoAnalysis(
            places=[
                make_place(
                    "Phở Thìn",
                    confidence="medium",
                    tips=["a"],
                    moments=[1.0],
                ),
                make_place(
                    unicodedata.normalize("NFD", "phở  thìn"),
                    confidence="high",
                    tips=["b", "a"],
                    moments=[7.0],
                ),
            ]
        ),
    )
    r = await p.extract(URL)

    assert len(r.places) == 1
    assert r.places[0].name == "Phở Thìn"
    assert r.places[0].tips == ["a", "b"]
    assert r.places[0].confidence == "high"
    assert len(r.places[0].frames) == 2


async def test_frames_per_place_clamped(tmp_path: Path, video: Path) -> None:
    p, _, _, _, _ = make_pipeline(
        tmp_path / "high",
        video,
        analysis=VideoAnalysis(
            places=[make_place(moments=[5.1, 5.7, 6.3, 6.9, 7.5, 8.1, 8.7])]
        ),
    )
    r_high = await p.extract(URL, frames_per_place=9)
    assert 1 <= len(r_high.places[0].frames) <= 5

    p_low, _, _, _, _ = make_pipeline(
        tmp_path / "low",
        video,
        analysis=VideoAnalysis(places=[make_place(moments=[5.1, 6.5])]),
    )
    r_low = await p_low.extract(URL, frames_per_place=0)
    assert len(r_low.places[0].frames) == 1


async def test_maps_default_from_settings(tmp_path: Path, video: Path) -> None:
    p, _, _, maps, _ = make_pipeline(tmp_path, video, maps_check_default=True)
    r = await p.extract(URL)

    assert r.places[0].maps is not None
    assert r.places[0].maps.status == "verified"
    assert maps.calls == 1


async def test_verify_maps_after_the_fact(tmp_path: Path, video: Path) -> None:
    p, _, analyzer, maps, _ = make_pipeline(tmp_path, video)
    await p.extract(URL)
    r = await p.verify_maps(URL)

    assert r.places[0].maps is not None
    assert r.places[0].maps.status == "verified"
    assert analyzer.calls == 1
    assert maps.calls == 1


async def test_verify_maps_retries_only_none_and_error(
    tmp_path: Path, video: Path
) -> None:
    maps = FakeMapsVerifier(
        statuses_by_name={"Place OK": "verified", "Place Err": "error"}
    )
    p, _, _, _, _ = make_pipeline(
        tmp_path,
        video,
        analysis=VideoAnalysis(
            places=[
                make_place("Place OK", moments=[1.0]),
                make_place("Place Err", moments=[6.0]),
            ]
        ),
        maps_check_default=True,
        maps_verifier=maps,
    )
    first = await p.extract(URL)
    assert first.places[0].maps is not None and first.places[0].maps.status == "verified"
    assert first.places[1].maps is not None and first.places[1].maps.status == "error"

    maps.statuses_by_name["Place Err"] = "verified"
    maps.verified_names.clear()
    second = await p.verify_maps(URL)

    assert maps.verified_names == ["Place Err"]
    assert second.places[1].maps is not None and second.places[1].maps.status == "verified"


async def test_verify_maps_without_extract_not_found(
    tmp_path: Path, video: Path
) -> None:
    p, _, _, _, _ = make_pipeline(tmp_path, video)
    with pytest.raises(ExtractError) as exc_info:
        await p.verify_maps(URL)

    assert exc_info.value.code == "not_found"
    assert exc_info.value.message == "I haven't processed this video yet; extract it first."


async def test_get_cached_and_not_found(tmp_path: Path, video: Path) -> None:
    p, _, _, _, _ = make_pipeline(tmp_path, video)
    with pytest.raises(ExtractError) as exc_info:
        await p.get(URL)
    assert exc_info.value.code == "not_found"
    assert exc_info.value.message == "I haven't processed this video yet; extract it first."

    extracted = await p.extract(URL)
    fetched = await p.get(SAME_VIDEO_OTHER_FORM)
    assert fetched == extracted


async def test_errors_propagate_and_nothing_cached(
    tmp_path: Path, video: Path
) -> None:
    p_dl, _, _, _, _ = make_pipeline(
        tmp_path / "dl",
        video,
        download_raises=ExtractError("download_blocked", "TikTok blocked the download."),
    )
    with pytest.raises(ExtractError) as dl_exc:
        await p_dl.extract(URL)
    assert dl_exc.value.code == "download_blocked"
    assert p_dl.store.get(KEY) is None

    p_an, _, _, _, _ = make_pipeline(
        tmp_path / "an",
        video,
        analyze_raises=ExtractError("gemini_failed", "Gemini failed."),
    )
    with pytest.raises(ExtractError) as an_exc:
        await p_an.extract(URL)
    assert an_exc.value.code == "gemini_failed"
    assert p_an.store.get(KEY) is None
