"""Unit tests for the Gemini video analyzer."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from google.genai import errors, types
import pytest

from travelvid.analyzer import (
    LOW_CONFIDENCE_DEFAULT_NOTE,
    POLL_INTERVAL_S,
    POLL_TIMEOUT_S,
    RATE_LIMIT_MESSAGE,
    GeminiAnalyzer,
)
from travelvid.config import Settings
from travelvid.downloader import DownloadedVideo
from travelvid.errors import ExtractError
from travelvid.models import AnalyzedPlace, VideoAnalysis


def make_settings() -> Settings:
    return Settings(
        gemini_api_key="test-api-key",
        gemini_model="gemini-flash-latest",
        mcp_secret="a" * 24,
        public_base_url="https://example.diskstation.me:8443",
        allowed_hosts=["example.diskstation.me"],
    )


def make_video(tmp_path: Path) -> DownloadedVideo:
    video_path = tmp_path / "video.mp4"
    video_path.write_bytes(b"fake-video-bytes")
    return DownloadedVideo(
        path=video_path,
        title="Sài Gòn 24h",
        uploader="TravelerVN",
        description="Street food tour in District 1",
        duration_s=60.0,
    )


def make_place(**overrides: object) -> AnalyzedPlace:
    data: dict[str, object] = {
        "name": "Bánh Mì Huỳnh Hoa",
        "name_evidence": "both",
        "confidence": "high",
        "uncertainty_note": None,
        "category": "food",
        "location_hint": "District 1, HCMC",
        "tips": ["Go before 5pm"],
        "moments": [12.5, 34.0],
    }
    data.update(overrides)
    return AnalyzedPlace(**data)


ANALYSIS = VideoAnalysis(
    places=[make_place()],
    general_tips=["Bring cash"],
)


def make_429_error() -> errors.ClientError:
    return errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": "Quota exceeded",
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


@dataclass
class FakeFile:
    name: str = "files/test-123"
    state: object = "PROCESSING"


@dataclass
class FakeResponse:
    parsed: object = None
    text: str | None = None
    candidates: list[object] = field(default_factory=list)


class FakeFiles:
    def __init__(
        self,
        states: list[object] | None = None,
        delete_raises: Exception | None = None,
    ) -> None:
        self._states = list(states) if states is not None else ["ACTIVE"]
        self._delete_raises = delete_raises
        self.upload_calls: list[object] = []
        self.get_calls = 0
        self.deleted_names: list[str] = []

    def upload(self, *, file: object) -> FakeFile:
        self.upload_calls.append(file)
        return FakeFile(name="files/test-123", state="PROCESSING")

    def get(self, *, name: str) -> FakeFile:
        idx = min(self.get_calls, len(self._states) - 1)
        state = self._states[idx]
        self.get_calls += 1
        return FakeFile(name=name, state=state)

    def delete(self, *, name: str) -> None:
        if self._delete_raises is not None:
            raise self._delete_raises
        self.deleted_names.append(name)


class FakeModels:
    def __init__(
        self,
        response: FakeResponse | None = None,
        always_429: bool = False,
        fail_429_times: int = 0,
        generate_raises: Exception | None = None,
    ) -> None:
        self._response = response if response is not None else FakeResponse(parsed=ANALYSIS)
        self._always_429 = always_429
        self._fail_429_times = fail_429_times
        self._generate_raises = generate_raises
        self.calls = 0
        self.last_model: str | None = None
        self.last_contents: list[object] | None = None
        self.last_config: types.GenerateContentConfig | None = None

    def generate_content(
        self,
        *,
        model: str,
        contents: list[object],
        config: types.GenerateContentConfig,
    ) -> FakeResponse:
        self.calls += 1
        self.last_model = model
        self.last_contents = contents
        self.last_config = config

        if self._generate_raises is not None:
            raise self._generate_raises
        if self._always_429 or self.calls <= self._fail_429_times:
            raise make_429_error()
        return self._response


class FakeClient:
    def __init__(
        self,
        *,
        parsed: object = ANALYSIS,
        text: str | None = None,
        states: list[object] | None = None,
        always_429: bool = False,
        fail_429_times: int = 0,
        generate_raises: Exception | None = None,
        delete_raises: Exception | None = None,
    ) -> None:
        self.files = FakeFiles(states=states, delete_raises=delete_raises)
        self.models = FakeModels(
            response=FakeResponse(parsed=parsed, text=text),
            always_429=always_429,
            fail_429_times=fail_429_times,
            generate_raises=generate_raises,
        )

    @property
    def last_prompt(self) -> str:
        assert self.models.last_contents is not None
        return str(self.models.last_contents[1])

    @property
    def last_config(self) -> types.GenerateContentConfig:
        assert self.models.last_config is not None
        return self.models.last_config

    @property
    def last_model(self) -> str:
        assert self.models.last_model is not None
        return self.models.last_model

    @property
    def get_calls(self) -> int:
        return self.files.get_calls

    @property
    def deleted(self) -> bool:
        return len(self.files.deleted_names) > 0


def noop(_seconds: float) -> None:
    return None


def test_returns_parsed_analysis(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(parsed=ANALYSIS)
    assert GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "vi") == ANALYSIS


def test_prompt_contains_language_and_metadata(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(parsed=ANALYSIS)
    GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "vi")
    prompt = fake.last_prompt
    assert "vi" in prompt
    assert video.title is not None and video.title in prompt
    assert video.uploader is not None and video.uploader in prompt
    assert video.description is not None and video.description in prompt
    assert "diacritics" in prompt


def test_uses_schema_and_model(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(parsed=ANALYSIS)
    GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    cfg = fake.last_config
    assert cfg.response_schema is VideoAnalysis
    assert cfg.response_mime_type == "application/json"
    assert cfg.temperature == 0.2
    assert fake.last_model == s.gemini_model


def test_waits_for_active(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(states=["PROCESSING", "PROCESSING", "ACTIVE"])
    GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    assert fake.get_calls == 3


def test_waits_for_active_with_file_state_enum(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(
        states=[types.FileState.PROCESSING, types.FileState.ACTIVE]
    )
    result = GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    assert result == ANALYSIS
    assert fake.get_calls == 2


def test_failed_file_state_raises_gemini_failed(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(states=["PROCESSING", "FAILED"])
    with pytest.raises(ExtractError) as exc_info:
        GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    assert exc_info.value.code == "gemini_failed"
    assert fake.deleted


def test_processing_timeout_raises_gemini_failed(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(states=["PROCESSING"])
    sleeps: list[float] = []
    with pytest.raises(ExtractError) as exc_info:
        GeminiAnalyzer(s, fake, sleep=sleeps.append).analyze(video, "en")
    assert exc_info.value.code == "gemini_failed"
    assert sum(sleeps) == POLL_TIMEOUT_S
    assert all(delay == POLL_INTERVAL_S for delay in sleeps)
    assert fake.deleted


def test_uploaded_file_deleted_on_error(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(generate_raises=make_server_error())
    with pytest.raises(ExtractError) as exc_info:
        GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    assert exc_info.value.code == "gemini_failed"
    assert fake.deleted


def test_delete_error_is_swallowed(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(parsed=ANALYSIS, delete_raises=RuntimeError("cleanup failed"))
    assert GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en") == ANALYSIS


def test_rate_limit_retries_then_errors(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(always_429=True)
    sleeps: list[float] = []
    with pytest.raises(ExtractError) as exc_info:
        GeminiAnalyzer(s, fake, sleep=sleeps.append).analyze(video, "en")
    assert exc_info.value.code == "gemini_rate_limited"
    assert exc_info.value.message == RATE_LIMIT_MESSAGE
    assert sleeps == [5, 15]


def test_rate_limit_recovers(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(fail_429_times=1, parsed=ANALYSIS)
    assert GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en") == ANALYSIS


def test_blocked_maps_to_gemini_blocked(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(parsed=None, text=None)
    with pytest.raises(ExtractError) as exc_info:
        GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    assert exc_info.value.code == "gemini_blocked"


def test_fallback_to_response_text_when_parsed_none(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    fake = FakeClient(parsed=None, text=ANALYSIS.model_dump_json())
    assert GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en") == ANALYSIS


def test_low_confidence_gets_note(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    analysis = VideoAnalysis(
        places=[
            make_place(confidence="low", uncertainty_note=None),
            make_place(confidence="low", uncertainty_note="  "),
            make_place(confidence="low", uncertainty_note="Sign partially obscured"),
        ]
    )
    fake = FakeClient(parsed=analysis)
    result = GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    assert result.places[0].uncertainty_note == LOW_CONFIDENCE_DEFAULT_NOTE
    assert result.places[1].uncertainty_note == LOW_CONFIDENCE_DEFAULT_NOTE
    assert result.places[2].uncertainty_note == "Sign partially obscured"


def test_moments_sorted_and_deduplicated(tmp_path: Path) -> None:
    s = make_settings()
    video = make_video(tmp_path)
    analysis = VideoAnalysis(
        places=[make_place(moments=[12.0, 3.5, 12.0, 1.0])]
    )
    fake = FakeClient(parsed=analysis)
    result = GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en")
    assert result.places[0].moments == [1.0, 3.5, 12.0]
