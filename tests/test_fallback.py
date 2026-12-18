"""Tests for overload retries and model fallback."""

from __future__ import annotations

from pathlib import Path

from google.genai import errors
import pytest

from travelvid.analyzer import OVERLOADED_MESSAGE, GeminiAnalyzer
from travelvid.config import Settings, load_settings
from travelvid.errors import ExtractError
from travelvid.retry import is_model_unusable_error, is_unavailable_error, with_model_fallback
from tests.test_analyzer import ANALYSIS, FakeClient, make_video
from tests.test_retry import make_429_error, make_server_error

BASE_ENV = {
    "GEMINI_API_KEY": "k",
    "MCP_SECRET": "a" * 24,
    "PUBLIC_BASE_URL": "https://x",
    "ALLOWED_HOSTS": "x",
}


def make_503() -> errors.ServerError:
    return errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})


def make_404() -> errors.ClientError:
    return errors.ClientError(404, {"error": {"code": 404, "message": "model not found", "status": "NOT_FOUND"}})


def settings(**kw: object) -> Settings:
    return Settings(gemini_api_key="k", mcp_secret="a" * 24, public_base_url="https://x", allowed_hosts=["x"], **kw)


def test_error_classification() -> None:
    assert is_unavailable_error(make_503())
    assert not is_unavailable_error(make_429_error())
    assert is_model_unusable_error(make_404())
    assert not is_model_unusable_error(make_429_error())
    assert not is_model_unusable_error(make_server_error())


def test_gemini_models_property() -> None:
    assert settings().gemini_models == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    assert settings(gemini_fallback_model="gemini-3.8-flash").gemini_models == ["gemini-3.8-flash"]
    assert load_settings({**BASE_ENV, "GEMINI_FALLBACK_MODEL": ""}).gemini_models == ["gemini-3.8-flash"]
    assert load_settings({**BASE_ENV, "GEMINI_FALLBACK_MODEL": " m2 "}).gemini_fallback_model == "m2"


def test_overload_is_retried_on_same_model() -> None:
    calls: list[str] = []
    sleeps: list[float] = []

    def call(model: str) -> str:
        calls.append(model)
        if len(calls) == 1:
            raise make_503()
        return "ok"

    assert with_model_fallback(["a", "b"], call, sleeps.append) == "ok"
    assert calls == ["a", "a"]
    assert sleeps == [5]


def test_falls_back_after_retries_exhausted() -> None:
    calls: list[str] = []

    def call(model: str) -> str:
        calls.append(model)
        if model == "a":
            raise make_503()
        return "ok"

    assert with_model_fallback(["a", "b"], call, lambda _s: None) == "ok"
    assert calls == ["a", "a", "a", "b"]


def test_falls_back_immediately_on_missing_model() -> None:
    calls: list[str] = []

    def call(model: str) -> str:
        calls.append(model)
        if model == "a":
            raise make_404()
        return "ok"

    assert with_model_fallback(["a", "b"], call, lambda _s: None) == "ok"
    assert calls == ["a", "b"]


@pytest.mark.parametrize("exc_factory", [make_429_error, make_server_error])
def test_no_fallback_for_rate_limit_or_other_errors(exc_factory) -> None:
    calls: list[str] = []

    def call(model: str) -> str:
        calls.append(model)
        raise exc_factory()

    with pytest.raises(errors.APIError):
        with_model_fallback(["a", "b"], call, lambda _s: None)
    assert set(calls) == {"a"}


def test_analyzer_uses_fallback_model(tmp_path: Path) -> None:
    fake = FakeClient(parsed=ANALYSIS)
    real_generate = fake.models.generate_content

    def generate(*, model, contents, config):
        if model == "gemini-3.8-flash":
            fake.models.last_model = model
            raise make_503()
        return real_generate(model=model, contents=contents, config=config)

    fake.models.generate_content = generate
    result = GeminiAnalyzer(settings(), fake, sleep=lambda _s: None).analyze(make_video(tmp_path), "en")
    assert result == ANALYSIS
    assert fake.last_model == "gemini-3.5-flash-lite"


def test_analyzer_overloaded_everywhere_has_clear_message(tmp_path: Path) -> None:
    fake = FakeClient(generate_raises=make_503())
    with pytest.raises(ExtractError) as exc_info:
        GeminiAnalyzer(settings(), fake, sleep=lambda _s: None).analyze(make_video(tmp_path), "en")
    assert exc_info.value.code == "gemini_failed"
    assert exc_info.value.message == OVERLOADED_MESSAGE
