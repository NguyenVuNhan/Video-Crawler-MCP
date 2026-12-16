"""Unit tests for ResultStore persistence, frame path validation, and purging."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from travelvid.models import ExtractionResult, Frame, Place, VideoInfo
from travelvid.store import ResultStore


def _make_result(created_at: datetime | None = None) -> ExtractionResult:
    return ExtractionResult(
        video=VideoInfo(
            url="https://www.youtube.com/watch?v=abc123XYZ_0",
            platform="youtube",
            title="Sài Gòn food tour",
            uploader="tester",
            duration_s=60.0,
        ),
        places=[
            Place(
                name="Bánh Mì Huỳnh Hoa",
                name_evidence="both",
                confidence="high",
                category="food",
                location_hint="Q1, HCMC",
                tips=["Go before 4pm"],
                frames=[
                    Frame(
                        t=12.5,
                        url="https://example.com/mcp/secret/frames/k1/0_0.jpg",
                        path="frames/k1/0_0.jpg",
                    )
                ],
            )
        ],
        general_tips=["Bring cash"],
        warnings=[],
        language="vi",
        created_at=created_at or datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
    )


def test_put_get_roundtrip(tmp_path: Path) -> None:
    store = ResultStore(tmp_path)
    result = _make_result()

    store.put("k1", result)

    assert store.get("k1") == result
    raw_json = (tmp_path / "results" / "k1.json").read_text(encoding="utf-8")
    assert "Bánh Mì Huỳnh Hoa" in raw_json


def test_get_missing_returns_none(tmp_path: Path) -> None:
    assert ResultStore(tmp_path).get("nope") is None


def test_frames_dir_and_frame_path(tmp_path: Path) -> None:
    store = ResultStore(tmp_path)
    frames = store.frames_dir("k1")
    assert frames.is_dir()

    existing = frames / "0_0.jpg"
    existing.write_bytes(b"jpegdata")

    assert store.frame_path("k1", "0_0.jpg") == existing
    assert store.frame_path("k1", "0_1.jpg") is None


@pytest.mark.parametrize(
    "name",
    ["../x.jpg", "..\\x.jpg", "a.jpg", "1_1.png", "1_1.jpg/../../etc", "0_0.jpg\n"],
)
def test_frame_path_rejects_bad_names(tmp_path: Path, name: str) -> None:
    store = ResultStore(tmp_path)
    frames = store.frames_dir("k1")
    (frames / "0_0.jpg").write_bytes(b"jpegdata")
    assert store.frame_path("k1", name) is None


def test_purge_older_than(tmp_path: Path) -> None:
    store = ResultStore(tmp_path)
    now = datetime.now(timezone.utc)
    old_result = _make_result(created_at=now - timedelta(days=40))
    fresh_result = _make_result(created_at=now - timedelta(days=5))

    store.put("old1", old_result)
    (store.frames_dir("old1") / "0_0.jpg").write_bytes(b"old")

    store.put("fresh1", fresh_result)
    (store.frames_dir("fresh1") / "0_0.jpg").write_bytes(b"fresh")

    removed = store.purge_older_than(30)

    assert removed == 1
    assert store.get("old1") is None
    assert not (tmp_path / "frames" / "old1").exists()
    assert store.get("fresh1") == fresh_result
    assert (tmp_path / "frames" / "fresh1" / "0_0.jpg").is_file()


@pytest.mark.parametrize("days", [0, -5])
def test_purge_older_than_non_positive_removes_nothing(
    tmp_path: Path, days: int
) -> None:
    store = ResultStore(tmp_path)
    old_result = _make_result(
        created_at=datetime.now(timezone.utc) - timedelta(days=40)
    )
    store.put("old1", old_result)

    assert store.purge_older_than(days) == 0
    assert store.get("old1") == old_result
