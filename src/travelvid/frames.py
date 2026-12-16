from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

BLUR_THRESHOLD: float = 100.0


@dataclass
class PickedFrame:
    """Selected video frame with its timestamp, sharpness score, and optional warning."""

    t: float
    image: np.ndarray
    score: float
    quality_warning: str | None = None


def _to_gray(img: np.ndarray) -> np.ndarray:
    """Convert a BGR image to grayscale if needed."""
    if img.ndim == 3:
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img


def sharpness(img: np.ndarray) -> float:
    """Compute sharpness as the variance of the grayscale Laplacian."""
    gray = _to_gray(img)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def is_blank(img: np.ndarray) -> bool:
    """Return True if the frame is too dark, too bright, or nearly uniform."""
    gray = _to_gray(img)
    mean = float(gray.mean())
    std = float(gray.std())
    return mean < 12.0 or mean > 243.0 or std < 5.0


def pick_best_frame(
    video_path: Path,
    t: float,
    window_s: float,
    duration_s: float | None = None,
) -> PickedFrame | None:
    """Pick the sharpest non-blank frame around `t` within `window_s`."""
    window = max(0.0, float(window_s))
    if duration_s is not None:
        if duration_s <= 0 or t < -window or t > duration_s + window:
            return None

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        cap.release()
        return None

    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        if duration_s is None:
            frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            if fps > 0 and frame_count > 0:
                duration_s = frame_count / fps

        if duration_s is not None:
            if duration_s <= 0 or t < -window or t > duration_s + window:
                return None
            start = max(0.0, t - window)
            end = min(duration_s, t + window)
        else:
            if t < -window:
                return None
            start = max(0.0, t - window)
            end = max(0.0, t + window)

        step = 0.1
        n_steps = int(round((end - start) / step))
        sample_times = [min(end, start + i * step) for i in range(n_steps + 1)]

        best: PickedFrame | None = None
        for sample_t in sample_times:
            cap.set(cv2.CAP_PROP_POS_MSEC, sample_t * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            if is_blank(frame):
                continue

            pos_frames = cap.get(cv2.CAP_PROP_POS_FRAMES)
            if fps > 0 and pos_frames >= 1:
                frame_t = (pos_frames - 1.0) / fps
            else:
                frame_t = sample_t

            score = sharpness(frame)
            if best is None or score > best.score:
                best = PickedFrame(
                    t=float(frame_t),
                    image=frame,
                    score=score,
                    quality_warning=None,
                )

        if best is None:
            return None

        warning = "Best available frame is blurry" if best.score < BLUR_THRESHOLD else None
        return PickedFrame(
            t=best.t,
            image=best.image,
            score=best.score,
            quality_warning=warning,
        )
    finally:
        cap.release()


def _ahash(img: np.ndarray) -> np.ndarray:
    """Compute an 8x8 boolean average hash for an image."""
    gray = _to_gray(img)
    small = cv2.resize(gray, (8, 8), interpolation=cv2.INTER_AREA)
    return small > small.mean()


def is_duplicate(a: np.ndarray, b: np.ndarray) -> bool:
    """Return True if two frames have 8x8 average-hash Hamming distance <= 5."""
    return int(np.count_nonzero(_ahash(a) != _ahash(b))) <= 5


def save_jpeg(img: np.ndarray, path: Path, quality: int) -> None:
    """Encode an image as JPEG and write it to `path`, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise OSError(f"Failed to encode JPEG for {path}")
    path.write_bytes(buf.tobytes())


def downscale_jpeg_bytes(img: np.ndarray, max_edge: int, quality: int) -> bytes:
    """Downscale an image so its longest edge <= `max_edge` (never upscale) and encode JPEG."""
    h, w = img.shape[:2]
    longest = max(h, w)
    if longest > max_edge:
        scale = max_edge / longest
        new_w = max(1, int(round(w * scale)))
        new_h = max(1, int(round(h * scale)))
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)

    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise ValueError("Failed to encode JPEG")
    return buf.tobytes()
