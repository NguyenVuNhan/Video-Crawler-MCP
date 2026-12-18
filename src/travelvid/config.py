"""Application configuration loaded from environment variables."""

from collections.abc import Mapping
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Settings(BaseModel):
    """Immutable server and pipeline settings."""

    model_config = ConfigDict(frozen=True)

    gemini_api_key: str
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str | None = "gemini-3.5-flash-lite"
    mcp_secret: str
    public_base_url: str
    allowed_hosts: list[str]
    data_dir: Path = Path("/data")
    config_dir: Path = Path("/config")
    maps_check_default: bool = False
    max_video_minutes: int = Field(default=15, ge=1)
    default_frames_per_place: int = Field(default=3, ge=1, le=5)
    frame_window_s: float = Field(default=1.5, gt=0)
    max_download_height: int = Field(default=1080, ge=1)
    inline_image_max_edge: int = Field(default=1024, ge=1)
    jpeg_quality: int = Field(default=90, ge=1, le=100)
    frame_retention_days: int = Field(default=0, ge=0)
    port: int = Field(default=8080, ge=1, le=65535)

    @field_validator("gemini_api_key")
    @classmethod
    def _validate_gemini_api_key(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("GEMINI_API_KEY must not be empty")
        return stripped

    @field_validator("gemini_model")
    @classmethod
    def _validate_gemini_model(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("GEMINI_MODEL must not be empty")
        return stripped

    @field_validator("gemini_fallback_model")
    @classmethod
    def _validate_gemini_fallback_model(cls, v: str | None) -> str | None:
        stripped = (v or "").strip()
        return stripped or None

    @field_validator("mcp_secret")
    @classmethod
    def _validate_mcp_secret(cls, v: str) -> str:
        stripped = v.strip()
        if len(stripped) < 24:
            raise ValueError("MCP_SECRET must be at least 24 characters")
        return stripped

    @field_validator("public_base_url")
    @classmethod
    def _validate_public_base_url(cls, v: str) -> str:
        stripped = v.strip().rstrip("/")
        if not stripped:
            raise ValueError("PUBLIC_BASE_URL must not be empty")
        return stripped

    @field_validator("allowed_hosts")
    @classmethod
    def _validate_allowed_hosts(cls, v: list[str]) -> list[str]:
        hosts = [item.strip() for item in v if item.strip()]
        if not hosts:
            raise ValueError("ALLOWED_HOSTS must contain at least one host")
        return hosts

    @property
    def gemini_models(self) -> list[str]:
        """Primary model, then the fallback model if set and different."""
        models = [self.gemini_model]
        if self.gemini_fallback_model and self.gemini_fallback_model != self.gemini_model:
            models.append(self.gemini_fallback_model)
        return models

    @property
    def cookies_path(self) -> Path | None:
        """Return the cookies.txt path if it exists inside config_dir."""
        candidate = self.config_dir / "cookies.txt"
        return candidate if candidate.is_file() else None


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    """Load and validate Settings from an environment mapping."""
    raw: dict[str, object] = {}
    for field_name in Settings.model_fields:
        env_key = field_name.upper()
        if env_key not in env:
            continue
        if field_name == "allowed_hosts":
            raw[field_name] = [
                part.strip() for part in env[env_key].split(",") if part.strip()
            ]
        else:
            raw[field_name] = env[env_key]
    return Settings.model_validate(raw)
