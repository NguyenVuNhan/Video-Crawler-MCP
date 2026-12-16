"""Shared retry helpers for rate-limited Gemini API calls."""

from __future__ import annotations

from collections.abc import Callable
import time
from typing import TypeVar

from google.genai import errors

RATE_LIMIT_RETRY_DELAYS: tuple[int, ...] = (5, 15)

T = TypeVar("T")


def is_rate_limit_error(exc: BaseException) -> bool:
    """Return True if exc is a Gemini APIError for HTTP 429 or RESOURCE_EXHAUSTED."""
    if not isinstance(exc, errors.APIError):
        return False
    return (
        getattr(exc, "code", None) == 429
        or str(getattr(exc, "status", "") or "").upper() == "RESOURCE_EXHAUSTED"
    )


def with_rate_limit_retry(
    fn: Callable[[], T],
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call fn, retrying rate-limit errors after 5s and 15s before re-raising."""
    for attempt in range(len(RATE_LIMIT_RETRY_DELAYS) + 1):
        try:
            return fn()
        except Exception as exc:
            if is_rate_limit_error(exc) and attempt < len(RATE_LIMIT_RETRY_DELAYS):
                sleep(RATE_LIMIT_RETRY_DELAYS[attempt])
                continue
            raise
    raise AssertionError("unreachable")  # pragma: no cover
