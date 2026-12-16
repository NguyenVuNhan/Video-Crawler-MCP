"""Unit tests for the Google Maps place verifier."""

from __future__ import annotations

from dataclasses import dataclass, field
import unicodedata

from google.genai import errors, types

from travelvid.config import Settings
from travelvid.maps import (
    FAILED_NOTE,
    RATE_LIMIT_NOTE,
    UNREADABLE_NOTE,
    GeminiMapsVerifier,
)
from travelvid.models import MapsInfo


def make_settings() -> Settings:
    return Settings(
        gemini_api_key="test-api-key",
        gemini_model="gemini-flash-latest",
        mcp_secret="a" * 24,
        public_base_url="https://example.diskstation.me:8443",
        allowed_hosts=["example.diskstation.me"],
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
class FakeMapsChunk:
    uri: str | None = None


@dataclass
class FakeGroundingChunk:
    maps: FakeMapsChunk | None = None


@dataclass
class FakeGroundingMetadata:
    grounding_chunks: list[FakeGroundingChunk] | None = None


@dataclass
class FakeCandidate:
    grounding_metadata: FakeGroundingMetadata | None = None


@dataclass
class FakeResponse:
    text: str | None = None
    candidates: list[FakeCandidate] = field(default_factory=list)


class FakeModels:
    def __init__(
        self,
        response: FakeResponse,
        *,
        always_429: bool = False,
        fail_429_times: int = 0,
        generate_raises: Exception | None = None,
    ) -> None:
        self._response = response
        self._always_429 = always_429
        self._fail_429_times = fail_429_times
        self._generate_raises = generate_raises
        self.calls = 0
        self.last_model: str | None = None
        self.last_contents: object = None
        self.last_config: types.GenerateContentConfig | None = None

    def generate_content(
        self,
        *,
        model: str,
        contents: object,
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
        text: str | None = None,
        maps_uri: str | None = None,
        candidates: list[FakeCandidate] | None = None,
        always_429: bool = False,
        fail_429_times: int = 0,
        generate_raises: Exception | None = None,
    ) -> None:
        if candidates is None:
            if maps_uri is not None:
                candidates = [
                    FakeCandidate(
                        grounding_metadata=FakeGroundingMetadata(
                            grounding_chunks=[
                                FakeGroundingChunk(maps=FakeMapsChunk(uri=maps_uri))
                            ]
                        )
                    )
                ]
            else:
                candidates = []
        self.models = FakeModels(
            response=FakeResponse(text=text, candidates=candidates),
            always_429=always_429,
            fail_429_times=fail_429_times,
            generate_raises=generate_raises,
        )

    @property
    def last_config(self) -> types.GenerateContentConfig:
        assert self.models.last_config is not None
        return self.models.last_config

    @property
    def last_prompt(self) -> str:
        assert self.models.last_contents is not None
        return str(self.models.last_contents)

    @property
    def last_model(self) -> str:
        assert self.models.last_model is not None
        return self.models.last_model


def noop(_seconds: float) -> None:
    return None


def verify_with(
    *,
    asked: str = "Bánh Mì Huỳnh Hoa",
    location_hint: str | None = "Q1, HCMC",
    category: str = "food",
    canonical: str | None = None,
    text: str | None = None,
    maps_uri: str | None = "https://maps.google.com/?cid=1",
    candidates: list[FakeCandidate] | None = None,
    always_429: bool = False,
    fail_429_times: int = 0,
    generate_raises: Exception | None = None,
    sleep: list[float] | None = None,
) -> MapsInfo:
    if text is None and canonical is not None:
        text = (
            f'{{"status":"verified","canonical_name":"{canonical}",'
            '"address":"26 Lê Thị Riêng, Q1","rating":4.4}'
        )
    fake = FakeClient(
        text=text,
        maps_uri=maps_uri,
        candidates=candidates,
        always_429=always_429,
        fail_429_times=fail_429_times,
        generate_raises=generate_raises,
    )
    sleep_fn = sleep.append if sleep is not None else noop
    return GeminiMapsVerifier(make_settings(), fake, sleep=sleep_fn).verify(
        asked, location_hint, category
    )


def test_verified_with_url() -> None:
    s = make_settings()
    fake = FakeClient(
        text='{"status":"verified","canonical_name":"Bánh Mì Huỳnh Hoa","address":"26 Lê Thị Riêng, Q1","rating":4.4}',
        maps_uri="https://maps.google.com/?cid=1",
    )
    info = GeminiMapsVerifier(s, fake, sleep=noop).verify(
        "Bánh Mì Huỳnh Hoa", "Q1, HCMC", "food"
    )
    assert (info.status, info.maps_url, info.name_mismatch) == (
        "verified",
        "https://maps.google.com/?cid=1",
        False,
    )
    assert info.canonical_name == "Bánh Mì Huỳnh Hoa"
    assert info.address == "26 Lê Thị Riêng, Q1"
    assert info.rating == 4.4
    assert info.note is None


def test_mismatch_flagged() -> None:
    info = verify_with(canonical="Bánh Mì Huỳnh Hoa", asked="Banh Mi Huynh Hoa 2")
    assert info.name_mismatch is True


def test_case_and_nfd_not_mismatch() -> None:
    info = verify_with(
        canonical="Phở Thìn",
        asked=unicodedata.normalize("NFD", "phở  thìn"),
    )
    assert info.name_mismatch is False


def test_unparsable_is_error_not_raise() -> None:
    info = verify_with(text="sorry")
    assert info.status == "error"
    assert info.note == UNREADABLE_NOTE


def test_rate_limit_is_error_not_raise() -> None:
    sleeps: list[float] = []
    info = verify_with(always_429=True, sleep=sleeps)
    assert info.status == "error"
    assert info.note == RATE_LIMIT_NOTE
    assert sleeps == [5, 15]


def test_uses_maps_tool() -> None:
    s = make_settings()
    fake = FakeClient(
        text='{"status":"verified","canonical_name":"Phở Thìn","address":"Hà Nội","rating":4.5}',
        maps_uri="https://maps.google.com/?cid=2",
    )
    GeminiMapsVerifier(s, fake, sleep=noop).verify("Phở Thìn", "Hà Nội", "food")
    assert fake.last_model == s.gemini_model
    assert fake.last_config.tools is not None
    assert fake.last_config.tools[0].google_maps is not None
    assert fake.last_config.temperature == 0
    assert "Phở Thìn" in fake.last_prompt
    assert "Hà Nội" in fake.last_prompt
    assert "food" in fake.last_prompt


def test_ambiguous_and_not_found_statuses() -> None:
    ambiguous = verify_with(
        text='{"status":"ambiguous","canonical_name":null,"address":null,"rating":null}'
    )
    assert ambiguous.status == "ambiguous"
    assert ambiguous.name_mismatch is False
    assert ambiguous.note is None

    not_found = verify_with(
        text='{"status":"not_found","canonical_name":null,"address":null,"rating":null}'
    )
    assert not_found.status == "not_found"
    assert not_found.name_mismatch is False
    assert not_found.note is None


def test_unknown_status_maps_to_error() -> None:
    info = verify_with(
        text='{"status":"maybe","canonical_name":"X","address":null,"rating":null}'
    )
    assert info.status == "error"
    assert info.note == UNREADABLE_NOTE


def test_json_embedded_in_prose_is_parsed() -> None:
    info = verify_with(
        text='Here is the result:\n{"status":"verified","canonical_name":"Phở Thìn","address":"13 Lò Đúc","rating":4.2}\nDone.',
        asked="Phở Thìn",
    )
    assert info.status == "verified"
    assert info.canonical_name == "Phở Thìn"
    assert info.address == "13 Lò Đúc"
    assert info.rating == 4.2


def test_missing_grounding_metadata_returns_none_url() -> None:
    cases = [
        [],
        [FakeCandidate(grounding_metadata=None)],
        [FakeCandidate(grounding_metadata=FakeGroundingMetadata(grounding_chunks=None))],
        [
            FakeCandidate(
                grounding_metadata=FakeGroundingMetadata(
                    grounding_chunks=[FakeGroundingChunk(maps=None)]
                )
            )
        ],
    ]
    for candidates in cases:
        info = verify_with(
            text='{"status":"verified","canonical_name":"Phở Thìn","address":"Hà Nội","rating":4.5}',
            asked="Phở Thìn",
            candidates=candidates,
        )
        assert info.status == "verified"
        assert info.maps_url is None


def test_other_exception_is_error_not_raise() -> None:
    for exc in (make_server_error(), RuntimeError("boom")):
        sleeps: list[float] = []
        info = verify_with(generate_raises=exc, sleep=sleeps)
        assert info.status == "error"
        assert info.note == FAILED_NOTE
        assert sleeps == []


def test_rate_limit_recovers() -> None:
    sleeps: list[float] = []
    info = verify_with(
        text='{"status":"verified","canonical_name":"Phở Thìn","address":"Hà Nội","rating":4.5}',
        asked="Phở Thìn",
        fail_429_times=1,
        sleep=sleeps,
    )
    assert info.status == "verified"
    assert sleeps == [5]
