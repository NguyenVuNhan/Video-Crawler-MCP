"""Shared retry and model-fallback helpers for Gemini API calls."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import logging
import time
from typing import TypeVar

from google.genai import errors

RATE_LIMIT_RETRY_DELAYS: tuple[int, ...] = (5, 15)

T = TypeVar("T")

logger = logging.getLogger(__name__)


def is_rate_limit_error(exc: BaseException) -> bool:
    """Return True if exc is a Gemini APIError for HTTP 429 or RESOURCE_EXHAUSTED."""
    if not isinstance(exc, errors.APIError):
        return False
    return (
        getattr(exc, "code", None) == 429
        or str(getattr(exc, "status", "") or "").upper() == "RESOURCE_EXHAUSTED"
    )


def is_unavailable_error(exc: BaseException) -> bool:
    """Return True if exc is a Gemini APIError for HTTP 503 / UNAVAILABLE (overloaded)."""
    if not isinstance(exc, errors.APIError):
        return False
    return (
        getattr(exc, "code", None) == 503
        or str(getattr(exc, "status", "") or "").upper() == "UNAVAILABLE"
    )


def is_model_unusable_error(exc: BaseException) -> bool:
    """Return True if another model may succeed: overloaded (503) or model not found (404)."""
    if is_unavailable_error(exc):
        return True
    return isinstance(exc, errors.APIError) and getattr(exc, "code", None) == 404


def with_rate_limit_retry(
    fn: Callable[[], T],
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call fn, retrying rate-limit and overload errors after 5s and 15s before re-raising."""
    for attempt in range(len(RATE_LIMIT_RETRY_DELAYS) + 1):
        try:
            return fn()
        except Exception as exc:
            retryable = is_rate_limit_error(exc) or is_unavailable_error(exc)
            if retryable and attempt < len(RATE_LIMIT_RETRY_DELAYS):
                sleep(RATE_LIMIT_RETRY_DELAYS[attempt])
                continue
            raise
    raise AssertionError("unreachable")  # pragma: no cover


def with_model_fallback(
    models: Sequence[str],
    call: Callable[[str], T],
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call call(model) with retries; on overload or missing model, move to the next model."""
    for index, model in enumerate(models):
        try:
            return with_rate_limit_retry(lambda: call(model), sleep)
        except Exception as exc:
            if index + 1 < len(models) and is_model_unusable_error(exc):
                logger.warning("Gemini model %s unusable (%s); falling back to %s", model, exc, models[index + 1])
                continue
            raise
    raise ValueError("models must not be empty")
