"""Domain error types for travelvid."""

from typing import Literal

ErrorCode = Literal[
    "invalid_url",
    "unsupported_url",
    "unsupported_post_type",
    "download_blocked",
    "login_required",
    "video_too_long",
    "gemini_rate_limited",
    "gemini_blocked",
    "gemini_failed",
    "not_found",
]

ERROR_CODES: frozenset[str] = frozenset(
    {
        "invalid_url",
        "unsupported_url",
        "unsupported_post_type",
        "download_blocked",
        "login_required",
        "video_too_long",
        "gemini_rate_limited",
        "gemini_blocked",
        "gemini_failed",
        "not_found",
    }
)


class ExtractError(Exception):
    """Structured extraction error with a machine-readable code and user-readable message."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
