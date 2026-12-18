"""Optional Google Maps place verification using Gemini Maps grounding."""

from __future__ import annotations

from collections.abc import Callable
import json
import time
from typing import Protocol
import unicodedata

from google import genai
from google.genai import types

from travelvid.config import Settings
from travelvid.models import MapsInfo, MapsStatus
from travelvid.prompts import MAPS_PROMPT
from travelvid.retry import is_rate_limit_error, with_model_fallback

UNREADABLE_NOTE = "Maps check returned an unreadable answer."
RATE_LIMIT_NOTE = "Google Maps check limit reached."
FAILED_NOTE = "Google Maps check failed."
_VALID_STATUSES = frozenset({"verified", "ambiguous", "not_found"})


class MapsVerifier(Protocol):
    """Protocol for place verification against Google Maps."""

    def verify(self, name: str, location_hint: str | None, category: str) -> MapsInfo: ...


def _norm(text: str) -> str:
    """Normalize text with NFC, casefold, and collapsed whitespace."""
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def _extract_first_json_object(text: str) -> dict[str, object] | None:
    """Parse and return the first JSON object found in text, or None."""
    decoder = json.JSONDecoder()
    idx = text.find("{")
    while idx != -1:
        try:
            obj, _ = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            idx = text.find("{", idx + 1)
            continue
        if isinstance(obj, dict):
            return obj
        idx = text.find("{", idx + 1)
    return None


def _extract_maps_url(response: object) -> str | None:
    """Return the first grounding chunk maps.uri from response, or None."""
    candidates = getattr(response, "candidates", None)
    if not candidates:
        return None
    grounding_metadata = getattr(candidates[0], "grounding_metadata", None)
    if grounding_metadata is None:
        return None
    chunks = getattr(grounding_metadata, "grounding_chunks", None)
    if not chunks:
        return None
    for chunk in chunks:
        maps_chunk = getattr(chunk, "maps", None)
        if maps_chunk is None:
            continue
        uri = getattr(maps_chunk, "uri", None)
        if isinstance(uri, str) and uri.strip():
            return uri.strip()
    return None


def _opt_str(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _opt_float(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


class GeminiMapsVerifier:
    """Google Maps verifier backed by Gemini Maps grounding."""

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

    def verify(self, name: str, location_hint: str | None, category: str) -> MapsInfo:
        """Verify a place on Google Maps; never raises on API or parsing errors."""
        prompt = MAPS_PROMPT.format(
            name=name,
            location_hint=location_hint or "unknown",
            category=category,
        )
        config = types.GenerateContentConfig(
            tools=[types.Tool(google_maps=types.GoogleMaps())],
            temperature=0,
        )
        try:
            client = self._get_client()
            response = with_model_fallback(
                self._settings.gemini_models,
                lambda model: client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=config,
                ),
                self._sleep,
            )
        except Exception as exc:
            if is_rate_limit_error(exc):
                return MapsInfo(status="error", note=RATE_LIMIT_NOTE)
            return MapsInfo(status="error", note=FAILED_NOTE)

        try:
            try:
                text = getattr(response, "text", None)
            except ValueError:
                text = None

            if not isinstance(text, str) or not text.strip():
                return MapsInfo(status="error", note=UNREADABLE_NOTE)

            data = _extract_first_json_object(text)
            if data is None:
                return MapsInfo(status="error", note=UNREADABLE_NOTE)

            raw_status = data.get("status")
            status: MapsStatus = (
                raw_status if isinstance(raw_status, str) and raw_status in _VALID_STATUSES else "error"
            )
            note = UNREADABLE_NOTE if status == "error" else None
            canonical_name = _opt_str(data.get("canonical_name"))
            address = _opt_str(data.get("address"))
            rating = _opt_float(data.get("rating"))
            maps_url = _extract_maps_url(response)
            name_mismatch = (
                canonical_name is not None and _norm(name) != _norm(canonical_name)
            )
            return MapsInfo(
                status=status,
                canonical_name=canonical_name,
                address=address,
                maps_url=maps_url,
                rating=rating,
                name_mismatch=name_mismatch,
                note=note,
            )
        except Exception:
            return MapsInfo(status="error", note=FAILED_NOTE)
