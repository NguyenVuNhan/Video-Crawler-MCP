"""Tests for the Starlette HTTP routes and MCP server tools."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
from pathlib import Path

import httpx
from mcp import Client
import numpy as np
import pytest

from travelvid import frames
from travelvid.config import Settings
from travelvid.errors import ExtractError
from travelvid.models import ExtractionResult, Frame, MapsInfo, Place, VideoInfo
from travelvid.server import MORE_SCREENSHOTS_NOTE, build_app, build_mcp
from travelvid.store import ResultStore

SECRET = "s" * 24
KEY = "a1b2c3d4e5f60708"
URL = "https://www.tiktok.com/@user/video/1234567890"


class FakePipeline:
    """In-memory fake pipeline implementing PipelineLike."""

    def __init__(
        self,
        *,
        extract_result: ExtractionResult | None = None,
        verify_result: ExtractionResult | None = None,
        get_result: ExtractionResult | None = None,
        extract_error: ExtractError | None = None,
        verify_error: ExtractError | None = None,
        get_error: ExtractError | None = None,
    ) -> None:
        self.extract_result = extract_result
        self.verify_result = verify_result
        self.get_result = get_result
        self.extract_error = extract_error
        self.verify_error = verify_error
        self.get_error = get_error
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def extract(
        self,
        url: str,
        language: str = "en",
        verify_on_maps: bool | None = None,
        frames_per_place: int | None = None,
    ) -> ExtractionResult:
        self.calls.append(
            (
                "extract",
                {
                    "url": url,
                    "language": language,
                    "verify_on_maps": verify_on_maps,
                    "frames_per_place": frames_per_place,
                },
            )
        )
        if self.extract_error is not None:
            raise self.extract_error
        assert self.extract_result is not None
        return self.extract_result

    async def verify_maps(self, url: str) -> ExtractionResult:
        self.calls.append(("verify_maps", {"url": url}))
        if self.verify_error is not None:
            raise self.verify_error
        assert self.verify_result is not None
        return self.verify_result

    async def get(self, url: str) -> ExtractionResult:
        self.calls.append(("get", {"url": url}))
        if self.get_error is not None:
            raise self.get_error
        assert self.get_result is not None
        return self.get_result


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        gemini_api_key="test-key",
        mcp_secret=SECRET,
        public_base_url="http://localhost:8080",
        allowed_hosts=["localhost", "localhost:*"],
        data_dir=tmp_path,
        config_dir=tmp_path,
    )


def _make_result(
    frame_paths: list[Path],
    *,
    maps: MapsInfo | None = None,
) -> ExtractionResult:
    frame_models = [
        Frame(
            t=12.4 + idx,
            url=f"http://localhost:8080/mcp/{SECRET}/frames/{KEY}/0_{idx}.jpg",
            path=str(path),
        )
        for idx, path in enumerate(frame_paths)
    ]
    return ExtractionResult(
        video=VideoInfo(
            url=URL,
            platform="tiktok",
            title="Saigon Food Tour",
            uploader="tester",
            duration_s=60.0,
        ),
        places=[
            Place(
                name="Bánh Mì Huỳnh Hoa",
                name_evidence="both",
                confidence="high",
                category="food",
                location_hint="District 1, HCMC",
                tips=["Arrive before 4pm"],
                frames=frame_models,
                maps=maps,
            )
        ],
        general_tips=["Bring cash"],
        warnings=[],
        language="vi",
        created_at=datetime(2026, 12, 16, tzinfo=timezone.utc),
    )


def _save_noise_frame(store: ResultStore, name: str = "0_0.jpg") -> Path:
    rng = np.random.default_rng(42)
    img = rng.integers(0, 256, size=(480, 640, 3), dtype=np.uint8)
    path = store.frames_dir(KEY) / name
    frames.save_jpeg(img, path, 90)
    return path


@pytest.fixture
def store_with_frame(tmp_path: Path) -> tuple[ResultStore, Path]:
    store = ResultStore(tmp_path)
    frame_path = _save_noise_frame(store, "0_0.jpg")
    store.put(KEY, _make_result([frame_path]))
    return store, frame_path


@pytest.fixture
def http_client(
    tmp_path: Path,
    store_with_frame: tuple[ResultStore, Path],
) -> httpx.AsyncClient:
    store, frame_path = store_with_frame
    settings = _make_settings(tmp_path)
    pipeline = FakePipeline(extract_result=_make_result([frame_path]))
    app = build_app(settings, pipeline, store)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
    )


async def test_wrong_secret_404(http_client: httpx.AsyncClient) -> None:
    async with http_client as client:
        response = await client.post("/mcp/wrong-secret/", json={})
    assert response.status_code == 404


async def test_frame_served_with_secret(http_client: httpx.AsyncClient) -> None:
    async with http_client as client:
        response = await client.get(f"/mcp/{SECRET}/frames/{KEY}/0_0.jpg")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert len(response.content) > 0


async def test_frame_wrong_secret_404(http_client: httpx.AsyncClient) -> None:
    async with http_client as client:
        response = await client.get(f"/mcp/nope/frames/{KEY}/0_0.jpg")
    assert response.status_code == 404


async def test_frame_traversal_404(http_client: httpx.AsyncClient) -> None:
    async with http_client as client:
        response = await client.get(
            f"/mcp/{SECRET}/frames/{KEY}/..%2F..%2Fresults%2F{KEY}.json"
        )
    assert response.status_code == 404


async def test_healthz(http_client: httpx.AsyncClient) -> None:
    async with http_client as client:
        response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.text == "ok"


async def test_tools_listed(tmp_path: Path) -> None:
    mcp_server = build_mcp(_make_settings(tmp_path), FakePipeline())
    async with Client(mcp_server) as client:
        listed = await client.list_tools()
    assert {tool.name for tool in listed.tools} == {
        "extract_travel_video",
        "verify_places_on_maps",
        "get_video_result",
    }


async def test_extract_returns_json_then_images(
    tmp_path: Path,
    store_with_frame: tuple[ResultStore, Path],
) -> None:
    _, frame_path = store_with_frame
    pipeline = FakePipeline(extract_result=_make_result([frame_path]))
    mcp_server = build_mcp(_make_settings(tmp_path), pipeline)

    async with Client(mcp_server) as client:
        result = await client.call_tool(
            "extract_travel_video",
            {"url": URL, "language": "vi"},
        )

    assert not result.is_error
    assert result.content[0].type == "text"
    assert "path" not in result.content[0].text
    payload = json.loads(result.content[0].text)
    assert payload["places"][0]["name"] == "Bánh Mì Huỳnh Hoa"
    assert result.content[1].type == "text"
    assert result.content[1].text == "Bánh Mì Huỳnh Hoa @ 12.4s"
    image_blocks = [block for block in result.content if block.type == "image"]
    assert len(image_blocks) == 1
    assert image_blocks[0].mime_type == "image/jpeg"
    assert len(base64.b64decode(image_blocks[0].data)) > 0
    assert pipeline.calls == [
        (
            "extract",
            {
                "url": URL,
                "language": "vi",
                "verify_on_maps": None,
                "frames_per_place": None,
            },
        )
    ]


async def test_inline_images_capped(
    tmp_path: Path,
    store_with_frame: tuple[ResultStore, Path],
) -> None:
    _, frame_path = store_with_frame
    pipeline = FakePipeline(extract_result=_make_result([frame_path] * 20))
    mcp_server = build_mcp(_make_settings(tmp_path), pipeline)

    async with Client(mcp_server) as client:
        result = await client.call_tool("extract_travel_video", {"url": URL})

    assert not result.is_error
    assert sum(block.type == "image" for block in result.content) == 12
    assert result.content[-1].type == "text"
    assert result.content[-1].text == MORE_SCREENSHOTS_NOTE


async def test_extract_error_is_tool_error(tmp_path: Path) -> None:
    pipeline = FakePipeline(
        extract_error=ExtractError("download_blocked", "TikTok blocked the download.")
    )
    mcp_server = build_mcp(_make_settings(tmp_path), pipeline)

    async with Client(mcp_server) as client:
        result = await client.call_tool("extract_travel_video", {"url": URL})

    assert result.is_error
    assert result.content[0].type == "text"
    assert "TikTok blocked" in result.content[0].text


async def test_missing_frame_file_skipped(tmp_path: Path) -> None:
    missing = tmp_path / "frames" / KEY / "missing.jpg"
    pipeline = FakePipeline(extract_result=_make_result([missing]))
    mcp_server = build_mcp(_make_settings(tmp_path), pipeline)

    async with Client(mcp_server) as client:
        result = await client.call_tool("extract_travel_video", {"url": URL})

    assert not result.is_error
    assert len(result.content) == 1
    assert result.content[0].type == "text"
    assert json.loads(result.content[0].text)["places"][0]["name"] == "Bánh Mì Huỳnh Hoa"


async def test_verify_and_get_tools(
    tmp_path: Path,
    store_with_frame: tuple[ResultStore, Path],
) -> None:
    _, frame_path = store_with_frame
    verified = _make_result(
        [frame_path],
        maps=MapsInfo(
            status="verified",
            canonical_name="Bánh Mì Huỳnh Hoa",
            address="26 Lê Thị Riêng, Q1",
            maps_url="https://maps.google.com/?cid=1",
            rating=4.4,
            name_mismatch=False,
        ),
    )
    pipeline = FakePipeline(
        verify_result=verified,
        get_result=verified,
    )
    mcp_server = build_mcp(_make_settings(tmp_path), pipeline)

    async with Client(mcp_server) as client:
        verify_res = await client.call_tool("verify_places_on_maps", {"url": URL})
        get_res = await client.call_tool("get_video_result", {"url": URL})

    assert not verify_res.is_error
    assert json.loads(verify_res.content[0].text)["places"][0]["maps"]["status"] == "verified"
    assert not get_res.is_error
    assert json.loads(get_res.content[0].text)["places"][0]["maps"]["status"] == "verified"

    failing_pipeline = FakePipeline(
        verify_error=ExtractError("not_found", "I haven't processed this video yet; extract it first."),
        get_error=ExtractError("not_found", "I haven't processed this video yet; extract it first."),
    )
    failing_server = build_mcp(_make_settings(tmp_path), failing_pipeline)
    async with Client(failing_server) as client:
        verify_err = await client.call_tool("verify_places_on_maps", {"url": URL})
        get_err = await client.call_tool("get_video_result", {"url": URL})

    assert verify_err.is_error
    assert "extract it first" in verify_err.content[0].text
    assert get_err.is_error
    assert "extract it first" in get_err.content[0].text
