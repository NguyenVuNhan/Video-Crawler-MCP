# Travel Video Extractor MCP: Design

Date: 2026-12-16
Status: Approved 2026-12-16

## 1. Intent

The user plans trips by chatting with Claude on their phone (the Claude mobile app), sometimes the Gemini app. While planning they collect short travel videos from YouTube, TikTok, Facebook and similar sites. Today they would have to watch each one and remember what was in it.

This project is a remote MCP server that lets the assistant take a pasted video link and return, for each place in the video:

- the **place name**, correct, with Vietnamese diacritics intact
- the **tips** said or shown about it (prices, timing, warnings, how to get there, what to order)
- **a few sharp screenshots** of the spot

The plan itself lives in the chat. This server only feeds the conversation: it does not store or build a travel plan.

**What would make it a failure even if it technically works** (the user's words: "wrong place names or blurry screenshots"):

- A place name stated confidently but wrong, misspelled or invented.
- Screenshots that are blurry, mid-transition, or mostly covered by text overlays.

## 2. Goals

1. One tool call turns one public video URL into structured places + tips + screenshots.
2. Works from the **Claude mobile app** via a claude.ai custom connector (primary target).
3. Supports YouTube, TikTok and Facebook at minimum; anything yt-dlp handles is a bonus.
4. Handles Vietnamese and English videos. Place names stay as spoken/written in the original; tips come back in the language the caller asks for (Claude passes the chat language).
5. Every place name carries its evidence (heard / seen on screen / both) and a confidence level; uncertain names are flagged, never asserted.
6. Optional Google Maps check per place: confirms existence and returns canonical name, address and a Maps link.
7. Runs self-hosted on the user's Synology DS224+ in Docker.

## 3. Non-goals

- No travel-plan document, itinerary builder, UI or web app.
- No long-video optimisation. Typical input is under 5 minutes; long videos may work but are not tuned for.
- No private/login-only content beyond what the user's own cookies file unlocks.
- No re-hosting or public sharing of downloaded videos. Source video files are working files only.
- No multi-user accounts. One owner.

## 4. Constraints and facts established

- **Hardware:** Synology DS224+ (Intel Celeron J4125, x86_64), runs Container Manager (Docker). Weak CPU: no local speech-to-text or vision models. Heavy understanding is outsourced to the Gemini API.
- **Network (confirmed by user):** The NAS has a Synology DDNS domain (`<name>.diskstation.me`; real hostname goes in config, not in the repo) and DSM is already publicly reachable over HTTPS on port **5001**. That proves there is a public IP and working port forwarding, so no tunnel is needed. Port 443 is not known to be forwarded. claude.ai connectors are called from Anthropic's servers, so the endpoint must be publicly reachable (a VPN-only address like Tailscale will not work).
- **Gemini API key is on the free tier (user).** Expect tight rate limits; Google may use free-tier inputs to improve its products (README must say so). No spend cap needed. Maps grounding availability/limits on the free tier must be confirmed by the builder.
- **Video understanding:** Gemini API (decided by the user). Gemini accepts YouTube URLs directly; other platforms need the file downloaded and uploaded (Files API or inline).
- **Maps check:** Google Maps grounding via the Gemini API (or Places API, builder's call). Research on 2026-12-16 found ~5,000 free grounded prompts/month, then ~$14/1,000, but figures vary by model. The builder must confirm on https://ai.google.dev/gemini-api/docs/pricing and that the chosen model supports Maps grounding.
- **Downloads break often.** As of Dec 2026 yt-dlp has open TikTok (challenge/cookie) and Facebook ("Cannot parse data", sign-in walls) issues. The design must assume breakage: easy updates, cookie support, explicit errors.
- **Claude mobile:** Remote custom connectors are officially supported on iOS/Android. It is **not confirmed** that images returned by a tool render inline on mobile, so every frame is also exposed as an HTTPS link.
- **Gemini app (bonus only):** Recent reports say custom MCP connectors can be added at gemini.google.com (not from the phone), then work on mobile; reportedly limited to personal accounts, English, and possibly the US during rollout. Do not design around it, and do not break it either.

## 5. Decisions

Each is marked **(user)** if the user decided it, **(my call)** if the planner decided it.

| # | Decision | Who |
|---|----------|-----|
| D1 | Claude mobile first; Gemini app a bonus | user |
| D2 | Gemini API does all video understanding (speech, on-screen text, visuals) | user |
| D3 | Google Maps check exists and is optional | user |
| D4 | Hosted on the DS224+ in Docker, exposed via the Synology DDNS domain + DSM reverse proxy | user (NAS/domain), my call (reverse proxy) |
| D4a | Do not share DSM's port 5001. Add a DSM reverse-proxy rule on its own port (default 443 if free on the router, else e.g. 8443) with the existing certificate, forwarded on the router. Builder must confirm claude.ai accepts a non-443 HTTPS port; if not, use 443. | my call |
| D13 | Photo slideshows / image posts (TikTok carousels, Facebook albums) are out of scope now and return a clear "unsupported post type" error. Keep the downloader/analyzer split so an image path can be added later. | user (scope), my call (shape) |
| D14 | Free tier: one configurable model, no automatic escalation to a stronger model; on rate-limit (429) retry briefly with backoff, then return a clear "Gemini free-tier limit reached, try again in a minute" error | my call |
| D5 | Maps check is a per-call flag; its default comes from server config (default: off) | my call |
| D6 | Language: Python 3.12, official `mcp` Python SDK over Streamable HTTP, `yt-dlp`, `ffmpeg`, `google-genai` SDK, OpenCV (headless) for frame scoring | my call |
| D7 | Access control: an unguessable secret path segment in the connector URL (e.g. `https://<name>.diskstation.me:<port>/mcp/<secret>/`) checked by the server; frame URLs carry the same secret or a signed token. Reason: claude.ai custom connectors take a URL and optional OAuth, not static headers; a full OAuth server is out of proportion for one user. | my call |
| D8 | Up to 3 frames per place by default (caller can ask for 1–5) | my call |
| D9 | Frames stored on the NAS at full resolution (JPEG, quality ~90). Source video deleted after processing. Results cached by normalized URL so re-asking is instant and free. | my call |
| D10 | Place names keep original spelling/diacritics; tips returned in caller-requested language (default: English) | my call |
| D12 | If no clean frame exists for a place (e.g. burned-in overlays throughout), return the best available frame with a per-frame `quality_warning`; never silently drop the screenshot | my call |
| D15 | Releases: GitHub Actions in the public repo `NguyenVuNhan/Video-Crawler-MCP` builds a `linux/amd64` image and publishes it to GHCR as `ghcr.io/nguyenvunhan/video-crawler-mcp`. A `vX.Y.Z` git tag publishes `X.Y.Z`, `X.Y` and `latest`; each push to `master` publishes `edge`. Tests must pass before publishing. The package is public so the NAS pulls without logging in. | user (GitHub release), my call (registry, tags, triggers) |
| D11 | Never invent a name. If Gemini cannot support a name from audio or screen, it is returned with `confidence: "low"` and an explanation, or omitted as a place and kept as a note | my call (from user's anti-goal) |

## 6. How it works

### 6.1 Flow for one URL

1. **Normalize** the URL (strip tracking params, resolve short links such as `vt.tiktok.com`, `fb.watch`) → cache key. Cache hit → return stored result.
2. **Fetch metadata and media** with yt-dlp: best available video quality (cap at 1080p), plus title, uploader, description and duration. The description often names places; pass it to Gemini as context. Use the cookies file if configured.
   - YouTube: Gemini can take the URL directly, but the server still needs the file locally for frame extraction, so download anyway (my call; keeps one code path).
3. **Understand** with Gemini: upload the video and ask for structured JSON (response schema enforced) with, per place:
   - `name` as spoken/written, `name_evidence` (`heard` | `on_screen` | `both`), `confidence` (`high` | `medium` | `low`), `uncertainty_note`
   - `category` (food, sight, stay, transport, shop, activity, other)
   - `tips[]` (short strings, in the requested language), including prices with currency as stated
   - `location_hint` (city/district as mentioned)
   - `moments[]`: timestamps (seconds) where the spot is **clearly visible**, preferring shots without heavy text overlay
   - plus video-level `general_tips[]` not tied to a place
   The prompt must say explicitly: do not guess names; prefer on-screen text spelling; keep Vietnamese diacritics.
4. **Pick frames:** for each moment, decode frames in a ±1.5 s window (ffmpeg), score each (Laplacian variance for sharpness; reject near-black/near-white and scene-cut frames; penalise large overlaid-text area if cheap to detect), keep the best. De-duplicate visually similar picks. Keep at most N per place.
5. **Optional Maps check** (if `verify_on_maps`): per place, query using name + location hint. Return `maps: {status: "verified" | "ambiguous" | "not_found", canonical_name, address, maps_url, rating?}`. A mismatch between the video's spelling and Maps' name is surfaced, not silently replaced.
6. **Store and return.** Save frames under `/data/frames/<cache_key>/`, save the JSON result, delete the source video.

### 6.2 MCP tools

- **`extract_travel_video(url, language="en", verify_on_maps=<config default>, frames_per_place=3)`**
  Returns the result below. Tool content = a concise text/JSON summary + inline image content for frames (downscaled, e.g. ≤1024px long edge, to keep the response light) + each frame's full-size HTTPS URL in the JSON.
- **`verify_places_on_maps(url)`**: runs the Maps check on an already-processed video without redoing the analysis (lets the user say "check those on Maps" afterwards).
- **`get_video_result(url)`**: returns a cached result, if one exists.

Multiple links: Claude calls the tool once per URL. A batch tool is not needed (my call).

Result shape (illustrative, builder may refine names):

```json
{
  "video": {"url": "...", "platform": "tiktok", "title": "...", "uploader": "...", "duration_s": 74},
  "places": [
    {
      "name": "Bánh Mì Huỳnh Hoa",
      "name_evidence": "both",
      "confidence": "high",
      "uncertainty_note": null,
      "category": "food",
      "location_hint": "District 1, Ho Chi Minh City",
      "tips": ["~65,000 VND per bánh mì", "Queue is shortest around 3pm"],
      "frames": [{"t": 12.4, "url": "https://<name>.diskstation.me:<port>/mcp/<secret>/frames/ab12/1.jpg"}],
      "maps": null
    }
  ],
  "general_tips": ["..."],
  "warnings": []
}
```

### 6.3 Errors

Every failure returns a clear, user-readable message the assistant can relay, never an empty or partial result dressed as complete:

- download blocked / needs login → "TikTok blocked the download; try updating cookies" (with the platform named)
- unsupported URL, video too long (configurable cap, default 15 min), Gemini quota/safety block, Maps quota exceeded (analysis still returned, `maps.status: "error"`)

### 6.4 Timing

Expected processing for a <5 min clip is tens of seconds (download + Gemini). The builder must check the claude.ai connector tool-call timeout. If one call cannot reliably finish in time, switch to start-job + poll (`extract_travel_video` returns `status: "processing"` and a `job_id`; Claude calls `get_video_result`). Prefer synchronous if it fits.

## 7. Deployment on the DS224+

- One Docker image (x86_64) with Python, ffmpeg and yt-dlp, published to GHCR (D15); `docker-compose.yml` for Container Manager pulls `ghcr.io/nguyenvunhan/video-crawler-mcp:latest`.
- The repo is public: no hostname, secret, API key or cookies may ever be committed or baked into the image.
- Volumes: `/data` (frames, results cache, SQLite or JSON index), `/config` (settings, optional `cookies.txt` in Netscape format).
- Settings via env/config: `GEMINI_API_KEY`, `GEMINI_MODEL` (default: a current Flash model, configurable), `MCP_SECRET`, `PUBLIC_BASE_URL`, `MAPS_CHECK_DEFAULT=false`, `MAX_VIDEO_MINUTES=15`, `DEFAULT_FRAMES_PER_PLACE=3`, retention days for frames (default: keep forever).
- **yt-dlp freshness:** update yt-dlp at container start (nightly channel, configurable) so breakages are fixed by a restart, not a rebuild.
- DSM reverse proxy: `https://<name>.diskstation.me:<port>` → container port (see D4a; DSM itself stays on 5001). Router must forward that port to the NAS. Long-lived/streaming HTTP must not be cut off by the proxy (check timeouts).
- A README with step-by-step setup: Container Manager project, reverse proxy rule, certificate, adding the custom connector on claude.ai (URL with secret), exporting cookies, and the Gemini-app bonus steps.

## 8. Testing

- Unit tests: URL normalization, cache, frame scoring (fixture images: sharp vs blurred vs black), result-schema validation, secret-path auth, error mapping.
- Gemini and Maps calls behind an interface with recorded-response fakes; no live API calls in the default test run.
- One opt-in live smoke test (env flag) per platform with a short public clip.
- Manual acceptance on the phone: paste a Vietnamese TikTok and an English YouTube Short into the Claude mobile app; names correct, screenshots sharp, links open.

## 9. Left to the builder

- Exact module layout, prompt wording, response schema field names.
- Maps grounding vs Places API (pick whichever is simplest with one Google key and confirm pricing).
- Overlay-text detection method, or skip it if Gemini's "clear view" timestamps are good enough.
- Sync vs job/poll (§6.4) after measuring.
- Whether the Gemini app connector needs OAuth; if so, document the gap. Do not add OAuth without asking.

## 10. Open risks

- TikTok/Facebook download breakage is outside our control; mitigated by updates, cookies and clear errors.
- Inline images may not render on Claude mobile; mitigated by HTTPS links.
- Exposing another port on the NAS has security cost; mitigated by the secret path, a minimal container and no other routes on that rule.
