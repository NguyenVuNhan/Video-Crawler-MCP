from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from travelvid.frames import (
    BLUR_THRESHOLD,
    PickedFrame,
    downscale_jpeg_bytes,
    is_blank,
    is_duplicate,
    pick_best_frame,
    save_jpeg,
    sharpness,
)


def checkerboard(
    width: int = 320,
    height: int = 240,
    block: int = 40,
    shift: int = 0,
) -> np.ndarray:
    """Create a synthetic BGR checkerboard frame."""
    y = (np.arange(height) + shift) // block
    x = (np.arange(width) + shift) // block
    pattern = ((y[:, None] + x[None, :]) % 2).astype(np.uint8) * 255
    return np.repeat(pattern[:, :, None], 3, axis=2)


def test_sharp_beats_blurred() -> None:
    img = checkerboard()
    blurred = cv2.GaussianBlur(img, (15, 15), 0)
    assert sharpness(img) > 10 * sharpness(blurred)


def test_picks_sharp_frame_near_blur(video: Path) -> None:
    f = pick_best_frame(video, t=3.5, window_s=1.5, duration_s=10)
    assert isinstance(f, PickedFrame)
    assert not (3.0 <= f.t < 5.0)
    assert f.quality_warning is None
    assert f.score >= BLUR_THRESHOLD


def test_never_picks_black(video: Path) -> None:
    f = pick_best_frame(video, t=4.5, window_s=0.4, duration_s=10)
    assert f is None or not is_blank(f.image)


def test_only_blurry_returns_warning(blurry_video: Path) -> None:
    f = pick_best_frame(blurry_video, t=1.0, window_s=0.5, duration_s=2)
    assert f is not None
    assert f.quality_warning == "Best available frame is blurry"
    assert f.score < BLUR_THRESHOLD


@pytest.mark.parametrize("t", [-5.0, 99.0])
def test_out_of_range_returns_none(video: Path, t: float) -> None:
    assert pick_best_frame(video, t=t, window_s=1.5, duration_s=10) is None


def test_edge_timestamp_clamped(video: Path) -> None:
    f = pick_best_frame(video, t=10.5, window_s=1.5, duration_s=10)
    assert f is not None


def test_duplicate_detection() -> None:
    img = checkerboard()
    assert is_duplicate(img, img)
    assert not is_duplicate(img, np.zeros_like(img))


def test_downscale_respects_max_edge() -> None:
    large = np.zeros((2000, 1000, 3), dtype=np.uint8) + 128
    encoded = downscale_jpeg_bytes(large, 1024, 90)
    decoded = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert max(decoded.shape[:2]) == 1024


def test_downscale_never_upscales() -> None:
    small = checkerboard(width=320, height=240)
    encoded = downscale_jpeg_bytes(small, 1024, 90)
    decoded = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape[:2] == (240, 320)


def test_save_jpeg_creates_parents(tmp_path: Path) -> None:
    out_path = tmp_path / "nested" / "dir" / "0_0.jpg"
    save_jpeg(checkerboard(), out_path, 90)
    assert out_path.exists()
    decoded = cv2.imdecode(np.frombuffer(out_path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    assert decoded.shape[:2] == (240, 320)


def test_is_blank_thresholds() -> None:
    dark = np.full((64, 64, 3), 10, dtype=np.uint8)
    bright = np.full((64, 64, 3), 245, dtype=np.uint8)
    flat_mid = np.full((64, 64, 3), 128, dtype=np.uint8)
    assert is_blank(dark)
    assert is_blank(bright)
    assert is_blank(flat_mid)
    assert not is_blank(checkerboard())
