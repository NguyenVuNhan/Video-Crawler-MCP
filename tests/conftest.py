from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest


def make_checkerboard(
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


def _write_video(path: Path, frames: list[np.ndarray], fps: float = 10.0) -> Path:
    """Write a list of BGR frames to an MP4 file using mp4v."""
    height, width = frames[0].shape[:2]
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps,
        (width, height),
    )
    if not writer.isOpened():
        writer.release()
        raise RuntimeError(f"Failed to open VideoWriter for {path}")
    try:
        for frame in frames:
            writer.write(frame)
    finally:
        writer.release()
    return path


@pytest.fixture
def checkerboard() -> np.ndarray:
    """Return a default 320x240 sharp checkerboard frame."""
    return make_checkerboard()


@pytest.fixture
def video(tmp_path: Path) -> Path:
    """Create a 10 s @ 10 fps synthetic MP4 with sharp, blurred, black, and shifted segments."""
    sharp = make_checkerboard()
    blurred = cv2.GaussianBlur(sharp, (25, 25), 0)
    black = np.zeros((240, 320, 3), dtype=np.uint8)

    frames: list[np.ndarray] = []
    for i in range(100):
        if i < 30:
            frames.append(sharp)
        elif i < 40:
            frames.append(blurred)
        elif i < 50:
            frames.append(black)
        else:
            frames.append(make_checkerboard(shift=(i - 50) * 4))

    return _write_video(tmp_path / "synthetic.mp4", frames, fps=10.0)


@pytest.fixture
def blurry_video(tmp_path: Path) -> Path:
    """Create a 2 s @ 10 fps synthetic MP4 where every frame is heavily blurred."""
    blurred = cv2.GaussianBlur(make_checkerboard(), (25, 25), 0)
    frames = [blurred for _ in range(20)]
    return _write_video(tmp_path / "blurry.mp4", frames, fps=10.0)
