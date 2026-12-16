"""Unit tests for shared Gemini rate-limit retry helpers."""

from __future__ import annotations

from google.genai import errors
import pytest

from travelvid.retry import (
    RATE_LIMIT_RETRY_DELAYS,
    is_rate_limit_error,
    with_rate_limit_retry,
)


def make_429_error(message: str = "Quota exceeded") -> errors.ClientError:
    return errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": message,
                "status": "RESOURCE_EXHAUSTED",
            }
        },
    )


def make_resource_exhausted_without_429() -> errors.ClientError:
    return errors.ClientError(
        400,
        {
            "error": {
                "code": 400,
                "message": "Resource exhausted",
                "status": "RESOURCE_EXHAUSTED",
            }
        },
    )


def make_server_error() -> errors.ServerError:
    return errors.ServerError(
        500,
        {
            "error": {
                "code": 500,
                "message": "Internal server error",
                "status": "INTERNAL",
            }
        },
    )


def test_is_rate_limit_error_429_code() -> None:
    assert is_rate_limit_error(make_429_error()) is True


def test_is_rate_limit_error_resource_exhausted_status() -> None:
    assert is_rate_limit_error(make_resource_exhausted_without_429()) is True


def test_is_rate_limit_error_other_api_error() -> None:
    assert is_rate_limit_error(make_server_error()) is False


def test_is_rate_limit_error_non_api_error() -> None:
    assert is_rate_limit_error(RuntimeError("boom")) is False


def test_with_rate_limit_retry_succeeds_first_try() -> None:
    sleeps: list[float] = []
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        return "ok"

    assert with_rate_limit_retry(fn, sleep=sleeps.append) == "ok"
    assert calls == 1
    assert sleeps == []


def test_with_rate_limit_retry_recovers_after_one_429() -> None:
    sleeps: list[float] = []
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise make_429_error()
        return "recovered"

    assert with_rate_limit_retry(fn, sleep=sleeps.append) == "recovered"
    assert calls == 2
    assert sleeps == [5]


def test_with_rate_limit_retry_recovers_after_two_429s() -> None:
    sleeps: list[float] = []
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise make_429_error()
        return "recovered"

    assert with_rate_limit_retry(fn, sleep=sleeps.append) == "recovered"
    assert calls == 3
    assert sleeps == list(RATE_LIMIT_RETRY_DELAYS) == [5, 15]


def test_with_rate_limit_retry_reraises_last_error_after_three_failures() -> None:
    sleeps: list[float] = []
    errors_raised = [
        make_429_error("first"),
        make_429_error("second"),
        make_429_error("third"),
    ]
    calls = 0

    def fn() -> str:
        nonlocal calls
        err = errors_raised[calls]
        calls += 1
        raise err

    with pytest.raises(errors.ClientError) as exc_info:
        with_rate_limit_retry(fn, sleep=sleeps.append)

    assert exc_info.value is errors_raised[2]
    assert calls == 3
    assert sleeps == [5, 15]


def test_with_rate_limit_retry_propagates_non_rate_limit_immediately() -> None:
    sleeps: list[float] = []
    err = make_server_error()
    calls = 0

    def fn() -> str:
        nonlocal calls
        calls += 1
        raise err

    with pytest.raises(errors.ServerError) as exc_info:
        with_rate_limit_retry(fn, sleep=sleeps.append)

    assert exc_info.value is err
    assert calls == 1
    assert sleeps == []
