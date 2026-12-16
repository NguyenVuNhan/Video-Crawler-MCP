"""Gemini video analysis using the google-genai SDK."""

from __future__ import annotations

from collections.abc import Callable
import time
from typing import Protocol

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from travelvid.config import Settings
from travelvid.downloader import DownloadedVideo
from travelvid.errors import ExtractError
from travelvid.models import VideoAnalysis
from travelvid.prompts import ANALYZE_PROMPT

POLL_INTERVAL_S = 2.0
POLL_TIMEOUT_S = 120.0
RATE_LIMIT_RETRY_DELAYS = (5, 15)
RATE_LIMIT_MESSAGE = "Gemini free-tier limit reached, try again in a minute."
LOW_CONFIDENCE_DEFAULT_NOTE = "Name not clearly heard or shown; please double-check."


class Analyzer(Protocol):
    """Protocol for video analysis implementations."""

    def analyze(self, video: DownloadedVideo, language: str) -> VideoAnalysis: ...


def _state_name(state: object) -> str:
    """Normalize a File.state enum or string to an uppercase state name."""
    if state is None:
        return ""
    if hasattr(state, "name"):
        return str(state.name).upper()
    text = str(state).upper()
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    return text


def _is_rate_limit_error(exc: errors.APIError) -> bool:
    """Return True if the APIError represents HTTP 429 or RESOURCE_EXHAUSTED."""
    return (
        getattr(exc, "code", None) == 429
        or str(getattr(exc, "status", "") or "").upper() == "RESOURCE_EXHAUSTED"
    )


def _format_api_error(exc: errors.APIError) -> str:
    """Build a short user-readable message for an unexpected Gemini APIError."""
    if exc.message:
        return f"Gemini failed to analyze the video: {exc.message}"
    return "Gemini failed to analyze the video."


class GeminiAnalyzer:
    """Video analyzer backed by Gemini Files API and structured generation."""

    def __init__(
        self,
        settings: Settings,
        client: genai.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._client = client
        self._sleep = sleep

    def _get_client(self) -> genai.Client:
        if self._client is None:
            self._client = genai.Client(api_key=self._settings.gemini_api_key)
        return self._client

    def _wait_for_active(self, client: genai.Client, uploaded: object) -> object:
        """Poll files.get every 2s until ACTIVE, FAILED, or 120s timeout."""
        initial_state = _state_name(getattr(uploaded, "state", None))
        if initial_state == "ACTIVE":
            return uploaded
        if initial_state == "FAILED":
            raise ExtractError(
                "gemini_failed",
                "Gemini failed to process the uploaded video.",
            )

        current = uploaded
        elapsed = 0.0
        while elapsed < POLL_TIMEOUT_S:
            current = client.files.get(name=current.name)
            state = _state_name(getattr(current, "state", None))
            if state == "ACTIVE":
                return current
            if state == "FAILED":
                raise ExtractError(
                    "gemini_failed",
                    "Gemini failed to process the uploaded video.",
                )
            self._sleep(POLL_INTERVAL_S)
            elapsed += POLL_INTERVAL_S

        raise ExtractError(
            "gemini_failed",
            "Gemini timed out while processing the uploaded video.",
        )

    def _generate_with_retry(
        self, client: genai.Client, uploaded: object, prompt: str
    ) -> object:
        """Call generate_content with 429 retries (5s then 15s)."""
        config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=VideoAnalysis,
            temperature=0.2,
        )
        for attempt in range(len(RATE_LIMIT_RETRY_DELAYS) + 1):
            try:
                return client.models.generate_content(
                    model=self._settings.gemini_model,
                    contents=[uploaded, prompt],
                    config=config,
                )
            except errors.APIError as exc:
                if _is_rate_limit_error(exc):
                    if attempt < len(RATE_LIMIT_RETRY_DELAYS):
                        self._sleep(RATE_LIMIT_RETRY_DELAYS[attempt])
                        continue
                    raise ExtractError("gemini_rate_limited", RATE_LIMIT_MESSAGE) from exc
                raise ExtractError("gemini_failed", _format_api_error(exc)) from exc

        raise ExtractError("gemini_rate_limited", RATE_LIMIT_MESSAGE)  # pragma: no cover

    def _parse_response(self, response: object) -> VideoAnalysis:
        """Extract VideoAnalysis from response.parsed or fallback to response.text."""
        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, VideoAnalysis):
            return parsed
        if parsed is not None:
            try:
                return VideoAnalysis.model_validate(parsed)
            except ValidationError as exc:
                raise ExtractError(
                    "gemini_failed",
                    "Gemini returned an invalid analysis response.",
                ) from exc

        try:
            text = getattr(response, "text", None)
        except ValueError:
            text = None

        if isinstance(text, str) and text.strip():
            try:
                return VideoAnalysis.model_validate_json(text)
            except ValidationError as exc:
                raise ExtractError(
                    "gemini_failed",
                    "Gemini returned an invalid JSON analysis response.",
                ) from exc

        raise ExtractError(
            "gemini_blocked",
            "Gemini blocked or returned an empty response for this video.",
        )

    def _post_validate(self, analysis: VideoAnalysis) -> VideoAnalysis:
        """Enforce low-confidence uncertainty notes and sort/dedupe moments."""
        validated_places = []
        for place in analysis.places:
            note = place.uncertainty_note
            if place.confidence == "low" and (note is None or not note.strip()):
                note = LOW_CONFIDENCE_DEFAULT_NOTE
            moments = sorted(set(place.moments))
            validated_places.append(
                place.model_copy(update={"uncertainty_note": note, "moments": moments})
            )
        return analysis.model_copy(update={"places": validated_places})

    def analyze(self, video: DownloadedVideo, language: str) -> VideoAnalysis:
        """Upload video to Gemini, wait for ACTIVE, generate structured analysis, and clean up."""
        client = self._get_client()
        prompt = ANALYZE_PROMPT.format(
            language=language,
            title=video.title or "",
            uploader=video.uploader or "",
            description=video.description or "",
        )
        uploaded = None
        try:
            try:
                uploaded = client.files.upload(file=video.path)
                active_file = self._wait_for_active(client, uploaded)
            except errors.APIError as exc:
                if _is_rate_limit_error(exc):
                    raise ExtractError("gemini_rate_limited", RATE_LIMIT_MESSAGE) from exc
                raise ExtractError("gemini_failed", _format_api_error(exc)) from exc

            response = self._generate_with_retry(client, active_file, prompt)
            analysis = self._parse_response(response)
            return self._post_validate(analysis)
        finally:
            if uploaded is not None and getattr(uploaded, "name", None):
                try:
                    client.files.delete(name=uploaded.name)
                except Exception:
                    pass
