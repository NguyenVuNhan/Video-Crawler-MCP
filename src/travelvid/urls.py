"""URL normalization, short-link resolution, and stable cache-key generation."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.error import URLError
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from travelvid.errors import ExtractError

Platform = Literal["youtube", "tiktok", "facebook", "other"]

SHORT_LINK_HOSTS = frozenset({"vt.tiktok.com", "vm.tiktok.com", "fb.watch"})
TRACKING_PARAMS = frozenset(
    {"si", "feature", "mibextid", "_r", "t", "fbclid", "igshid"}
)

_INVALID_URL_MSG = "That doesn't look like a video link."
_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YT_PATH_RE = re.compile(r"^/(?:shorts|embed|live|v)/([A-Za-z0-9_-]{11})(?:/|$)")
_TIKTOK_VIDEO_RE = re.compile(r"/video/(\d+)")
_FB_REEL_RE = re.compile(r"/reel/(\d+)")
_FB_VIDEOS_RE = re.compile(r"/videos/(?:[^/]+/)?(\d+)")


@dataclass(frozen=True)
class NormalizedUrl:
    """Canonicalized video URL with detected platform and deterministic cache key."""

    url: str
    platform: Platform
    key: str


def resolve_redirect(url: str) -> str:
    """Follow HTTP redirects with a 10 s timeout, returning *url* unchanged on failure."""
    headers = {"User-Agent": "Mozilla/5.0"}
    for method in ("HEAD", "GET"):
        req = Request(url, headers=headers, method=method)
        try:
            with urlopen(req, timeout=10) as resp:
                return resp.geturl()
        except (URLError, OSError, ValueError):
            continue
    return url


def _sha256_prefix(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _parse_http_url(raw: str) -> SplitResult | None:
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return None
    return parsed


def _strip_tracking(parsed: SplitResult) -> str:
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS
    ]
    netloc = parsed.netloc
    if parsed.hostname:
        host_lower = parsed.hostname.lower()
        if parsed.port is not None:
            netloc = f"{host_lower}:{parsed.port}"
        else:
            netloc = host_lower
    return urlunsplit(
        (
            parsed.scheme.lower(),
            netloc,
            parsed.path,
            urlencode(kept_query),
            "",
        )
    )


def _is_host(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def _extract_youtube_id(host: str, parsed: SplitResult) -> str | None:
    if host == "youtu.be":
        candidate = parsed.path.lstrip("/").split("/", 1)[0]
        return candidate if _YT_ID_RE.fullmatch(candidate) else None

    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        if k == "v" and _YT_ID_RE.fullmatch(v):
            return v

    match = _YT_PATH_RE.match(parsed.path)
    return match.group(1) if match else None


def normalize_url(
    raw: str,
    resolve: Callable[[str], str] = resolve_redirect,
) -> NormalizedUrl:
    """Validate, optionally resolve short links, and normalize *raw* into a `NormalizedUrl`."""
    if not isinstance(raw, str):
        raise ExtractError("invalid_url", _INVALID_URL_MSG)

    cleaned = raw.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise ExtractError("invalid_url", _INVALID_URL_MSG)

    parsed = _parse_http_url(cleaned)
    if parsed is None or parsed.hostname is None:
        raise ExtractError("invalid_url", _INVALID_URL_MSG)

    host = parsed.hostname.lower()
    if host in SHORT_LINK_HOSTS:
        resolved = resolve(cleaned)
        resolved_parsed = _parse_http_url(resolved.strip()) if isinstance(resolved, str) else None
        if resolved_parsed is not None and resolved_parsed.hostname is not None:
            parsed = resolved_parsed
            host = resolved_parsed.hostname.lower()

    if host == "youtu.be" or _is_host(host, "youtube.com") or _is_host(host, "youtube-nocookie.com"):
        platform: Platform = "youtube"
        video_id = _extract_youtube_id(host, parsed)
        if video_id:
            canonical = f"https://www.youtube.com/watch?v={video_id}"
            return NormalizedUrl(
                url=canonical,
                platform=platform,
                key=_sha256_prefix(f"{platform}:{video_id}"),
            )
        stripped = _strip_tracking(parsed)
        return NormalizedUrl(url=stripped, platform=platform, key=_sha256_prefix(stripped))

    if _is_host(host, "tiktok.com"):
        platform = "tiktok"
        match = _TIKTOK_VIDEO_RE.search(parsed.path)
        if match:
            video_id = match.group(1)
            canonical = f"https://www.tiktok.com/video/{video_id}"
            return NormalizedUrl(
                url=canonical,
                platform=platform,
                key=_sha256_prefix(f"{platform}:{video_id}"),
            )
        stripped = _strip_tracking(parsed)
        return NormalizedUrl(url=stripped, platform=platform, key=_sha256_prefix(stripped))

    if host == "fb.watch" or _is_host(host, "facebook.com") or _is_host(host, "fb.com"):
        platform = "facebook"
        reel_match = _FB_REEL_RE.search(parsed.path)
        if reel_match:
            video_id = reel_match.group(1)
            canonical = f"https://www.facebook.com/reel/{video_id}"
            return NormalizedUrl(
                url=canonical,
                platform=platform,
                key=_sha256_prefix(f"{platform}:{video_id}"),
            )

        videos_match = _FB_VIDEOS_RE.search(parsed.path)
        if videos_match:
            video_id = videos_match.group(1)
            canonical = f"https://www.facebook.com/videos/{video_id}"
            return NormalizedUrl(
                url=canonical,
                platform=platform,
                key=_sha256_prefix(f"{platform}:{video_id}"),
            )

        if parsed.path.startswith("/watch"):
            for k, v in parse_qsl(parsed.query, keep_blank_values=True):
                if k == "v" and v.isdigit():
                    canonical = f"https://www.facebook.com/videos/{v}"
                    return NormalizedUrl(
                        url=canonical,
                        platform=platform,
                        key=_sha256_prefix(f"{platform}:{v}"),
                    )

        stripped = _strip_tracking(parsed)
        return NormalizedUrl(url=stripped, platform=platform, key=_sha256_prefix(stripped))

    stripped = _strip_tracking(parsed)
    return NormalizedUrl(url=stripped, platform="other", key=_sha256_prefix(stripped))
