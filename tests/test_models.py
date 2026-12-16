"""Tests for travelvid.models and travelvid.errors."""

from datetime import datetime, timezone

from pydantic import ValidationError
import pytest

from travelvid.errors import ERROR_CODES, ExtractError
from travelvid.models import (
    AnalyzedPlace,
    ExtractionResult,
    Frame,
    MapsInfo,
    Place,
    VideoAnalysis,
    VideoInfo,
)


def _sample_place_kwargs() -> dict[str, object]:
    return {
        "name": "Bánh Mì Huỳnh Hoa",
        "name_evidence": "both",
        "confidence": "high",
        "uncertainty_note": None,
        "category": "food",
        "location_hint": "District 1, Ho Chi Minh City",
        "tips": ["~65,000 VND per bánh mì"],
        "moments": [12.4],
    }


def test_result_roundtrip_keeps_diacritics():
    result = ExtractionResult(
        video=VideoInfo(
            url="https://www.tiktok.com/@u/video/123",
            platform="tiktok",
            title="Sài Gòn food tour",
            uploader="foodie",
            duration_s=74.0,
        ),
        places=[
            Place(
                name="Bánh Mì Huỳnh Hoa",
                name_evidence="both",
                confidence="high",
                uncertainty_note=None,
                category="food",
                location_hint="District 1, Ho Chi Minh City",
                tips=["~65,000 VND per bánh mì"],
                frames=[
                    Frame(
                        t=12.4,
                        url="https://example.diskstation.me:8443/mcp/secret/frames/ab12/0_0.jpg",
                        path="/data/frames/ab12/0_0.jpg",
                        quality_warning=None,
                    )
                ],
                maps=MapsInfo(
                    status="verified",
                    canonical_name="Bánh Mì Huỳnh Hoa",
                    address="26 Lê Thị Riêng, Quận 1",
                    maps_url="https://maps.google.com/?cid=1",
                    rating=4.4,
                    name_mismatch=False,
                    note=None,
                ),
            )
        ],
        general_tips=["Bring cash"],
        warnings=[],
        language="vi",
        created_at=datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc),
    )

    dumped = result.model_dump_json()
    assert "Bánh Mì Huỳnh Hoa" in dumped
    assert ExtractionResult.model_validate_json(dumped) == result


def test_invalid_confidence_rejected():
    with pytest.raises(ValidationError):
        AnalyzedPlace(**{**_sample_place_kwargs(), "confidence": "sure"})


def test_invalid_evidence_and_category_rejected():
    with pytest.raises(ValidationError):
        AnalyzedPlace(**{**_sample_place_kwargs(), "name_evidence": "guessed"})
    with pytest.raises(ValidationError):
        AnalyzedPlace(**{**_sample_place_kwargs(), "category": "museum"})


def test_video_analysis_roundtrip():
    analysis = VideoAnalysis(
        places=[AnalyzedPlace(**_sample_place_kwargs())],
        general_tips=["Go early"],
    )
    dumped = analysis.model_dump_json()
    assert VideoAnalysis.model_validate_json(dumped) == analysis


def test_extract_error_fields():
    assert len(ERROR_CODES) == 10
    err = ExtractError("download_blocked", "TikTok blocked the download.")
    assert err.code == "download_blocked"
    assert err.message == "TikTok blocked the download."
    assert str(err) == "TikTok blocked the download."
