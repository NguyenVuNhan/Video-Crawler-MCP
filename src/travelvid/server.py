"""Starlette ASGI app, secret-path auth, frame route, and MCP server tools."""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import hmac
from typing import Protocol

import cv2
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ImageContent, TextContent
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route

from travelvid import frames
from travelvid.config import Settings
from travelvid.errors import ExtractError
from travelvid.models import ExtractionResult
from travelvid.store import ResultStore

MAX_INLINE_IMAGES = 12
MORE_SCREENSHOTS_NOTE = "More screenshots are available via the links in the JSON."


class PipelineLike(Protocol):
    """Async extraction pipeline interface consumed by the MCP server."""

    async def extract(
        self,
        url: str,
        language: str = "en",
        verify_on_maps: bool | None = None,
        frames_per_place: int | None = None,
    ) -> ExtractionResult: ...

    async def verify_maps(self, url: str) -> ExtractionResult: ...

    async def get(self, url: str) -> ExtractionResult: ...


def render_result(
    result: ExtractionResult,
    settings: Settings,
) -> list[TextContent | ImageContent]:
    """Render an extraction result as JSON text followed by capped inline JPEG frames."""
    json_text = result.model_dump_json(
        indent=1,
        exclude={"places": {"__all__": {"frames": {"__all__": {"path"}}}}},
    )
    blocks: list[TextContent | ImageContent] = [
        TextContent(type="text", text=json_text),
    ]

    image_count = 0
    truncated = False
    for place in result.places:
        for frame in place.frames:
            if image_count >= MAX_INLINE_IMAGES:
                truncated = True
                break
            img = cv2.imread(frame.path)
            if img is None:
                continue
            jpeg_bytes = frames.downscale_jpeg_bytes(
                img,
                settings.inline_image_max_edge,
                settings.jpeg_quality,
            )
            encoded = base64.b64encode(jpeg_bytes).decode("ascii")
            blocks.append(
                TextContent(type="text", text=f"{place.name} @ {frame.t:.1f}s")
            )
            blocks.append(
                ImageContent(type="image", data=encoded, mime_type="image/jpeg")
            )
            image_count += 1
        if truncated:
            break

    if truncated:
        blocks.append(TextContent(type="text", text=MORE_SCREENSHOTS_NOTE))

    return blocks


def build_mcp(settings: Settings, pipeline: PipelineLike) -> MCPServer:
    """Create the MCPServer instance and register the travelvid tools."""
    mcp = MCPServer("travelvid")

    @mcp.tool(
        description=(
            "Extract the places, tips and screenshots from a travel video "
            "(YouTube, TikTok, Facebook and more). Pass `language` as the "
            "language the user is chatting in (e.g. 'vi', 'en'). Set "
            "`verify_on_maps` true when the user asks to check places on "
            "Google Maps. Call once per link."
        )
    )
    async def extract_travel_video(
        url: str,
        language: str = "en",
        verify_on_maps: bool | None = None,
        frames_per_place: int | None = None,
    ) -> list[TextContent | ImageContent]:
        try:
            result = await pipeline.extract(
                url,
                language=language,
                verify_on_maps=verify_on_maps,
                frames_per_place=frames_per_place,
            )
        except ExtractError as err:
            raise ToolError(err.message) from err
        return render_result(result, settings)

    @mcp.tool(
        description="Check the places from an already-extracted video on Google Maps."
    )
    async def verify_places_on_maps(
        url: str,
    ) -> list[TextContent | ImageContent]:
        try:
            result = await pipeline.verify_maps(url)
        except ExtractError as err:
            raise ToolError(err.message) from err
        return render_result(result, settings)

    @mcp.tool(
        description="Return the saved result for a video extracted earlier."
    )
    async def get_video_result(
        url: str,
    ) -> list[TextContent | ImageContent]:
        try:
            result = await pipeline.get(url)
        except ExtractError as err:
            raise ToolError(err.message) from err
        return render_result(result, settings)

    return mcp


def build_app(
    settings: Settings,
    pipeline: PipelineLike,
    store: ResultStore,
) -> Starlette:
    """Build the Starlette app with frame serving, healthz, and secret-mounted MCP."""
    mcp = build_mcp(settings, pipeline)
    mcp_http_app = mcp.streamable_http_app(
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(
            allowed_hosts=settings.allowed_hosts,
        ),
    )

    async def serve_frame(request: Request) -> Response:
        secret = request.path_params["secret"]
        if not hmac.compare_digest(secret, settings.mcp_secret):
            return PlainTextResponse("Not Found", status_code=404)
        path = store.frame_path(
            request.path_params["key"],
            request.path_params["name"],
        )
        if path is None:
            return PlainTextResponse("Not Found", status_code=404)
        return FileResponse(path, media_type="image/jpeg")

    async def healthz(_request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        if settings.frame_retention_days > 0:
            store.purge_older_than(settings.frame_retention_days)
        async with mcp.session_manager.run():
            yield

    routes = [
        Route("/mcp/{secret}/frames/{key}/{name}", endpoint=serve_frame, methods=["GET"]),
        Route("/healthz", endpoint=healthz, methods=["GET"]),
        Mount(f"/mcp/{settings.mcp_secret}", app=mcp_http_app),
    ]
    return Starlette(routes=routes, lifespan=lifespan)
