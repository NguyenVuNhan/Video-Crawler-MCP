"""Pydantic models for Gemini video analysis and extraction results."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Evidence = Literal["heard", "on_screen", "both"]
Confidence = Literal["high", "medium", "low"]
Category = Literal["food", "sight", "stay", "transport", "shop", "activity", "other"]
MapsStatus = Literal["verified", "ambiguous", "not_found", "error"]


class AnalyzedPlace(BaseModel):
    """A single place extracted by Gemini from the video."""

    name: str
    name_evidence: Evidence
    confidence: Confidence
    uncertainty_note: str | None = None
    category: Category
    location_hint: str | None = None
    tips: list[str] = Field(default_factory=list)
    moments: list[float] = Field(default_factory=list)


class VideoAnalysis(BaseModel):
    """Structured response schema returned by Gemini video understanding."""

    places: list[AnalyzedPlace] = Field(default_factory=list)
    general_tips: list[str] = Field(default_factory=list)


class Frame(BaseModel):
    """A selected video frame saved on disk and exposed via HTTPS."""

    t: float
    url: str
    path: str
    quality_warning: str | None = None


class MapsInfo(BaseModel):
    """Optional Google Maps verification result for a place."""

    status: MapsStatus
    canonical_name: str | None = None
    address: str | None = None
    maps_url: str | None = None
    rating: float | None = None
    name_mismatch: bool = False
    note: str | None = None


class Place(BaseModel):
    """A place with selected frames and optional Maps verification."""

    name: str
    name_evidence: Evidence
    confidence: Confidence
    uncertainty_note: str | None = None
    category: Category
    location_hint: str | None = None
    tips: list[str] = Field(default_factory=list)
    frames: list[Frame] = Field(default_factory=list)
    maps: MapsInfo | None = None


class VideoInfo(BaseModel):
    """Metadata about the processed source video."""

    url: str
    platform: str
    title: str | None = None
    uploader: str | None = None
    duration_s: float | None = None


class ExtractionResult(BaseModel):
    """Complete cached and returned result for a processed video URL."""

    video: VideoInfo
    places: list[Place] = Field(default_factory=list)
    general_tips: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    language: str = "en"
    created_at: datetime
