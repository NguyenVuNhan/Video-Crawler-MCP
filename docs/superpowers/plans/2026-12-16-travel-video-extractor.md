# Travel Video Extractor MCP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A self-hosted remote MCP server that turns a pasted travel-video URL into places, tips and sharp screenshots for the Claude mobile app, released as a container on GHCR.

**Architecture:** One Python package (`travelvid`) with small single-purpose modules: URL normalization → yt-dlp download → Gemini video analysis → OpenCV frame picking → optional Gemini Maps check → JSON/frames store. A `Pipeline` composes them behind injectable interfaces so every stage is testable with fakes. A Starlette app mounts the MCP Streamable HTTP endpoint and a frame-file route under a secret path; it ships as one Docker container for a Synology DS224+, built and published to GHCR by GitHub Actions.

**Tech Stack:** Python 3.12, `mcp` (official Python SDK; `MCPServer`, called `FastMCP` in v1 — use whichever the installed major version exposes, same decorator API), `starlette` + `uvicorn`, `yt-dlp`, `google-genai`, `opencv-python-headless`, `numpy`, `pydantic` v2, `pytest`, `pytest-asyncio`. ffmpeg (system) only for yt-dlp stream merging. GitHub Actions: `actions/checkout@v5`, `actions/setup-python@v6`, `docker/setup-buildx-action@v4`, `docker/login-action@v4`, `docker/metadata-action@v6`, `docker/build-push-action@v7` (confirm each is the current major when writing).

**Spec:** `docs/superpowers/specs/2026-12-16-travel-video-extractor-design.md`

## Global Constraints

- Python 3.12; package lives in `src/travelvid/`; tests in `tests/`.
- Never put the real hostname, secret, or API key in the repo; only in `.env` (git-ignored). `.env.example` uses `<name>.diskstation.me`.
- All JSON written with `ensure_ascii=False`, UTF-8. Place names keep original spelling and Vietnamese diacritics; never transliterate.
- Never invent a place name: names without audio or on-screen support come back `confidence: "low"` with a non-empty `uncertainty_note`.
- Frame files named by index (`<place_idx>_<frame_idx>.jpg`), never by place name.
- Default tests make no network calls. Live tests run only when `TRAVELVID_LIVE=1`.
- Config defaults: `MAPS_CHECK_DEFAULT=false`, `MAX_VIDEO_MINUTES=15`, `DEFAULT_FRAMES_PER_PLACE=3` (allowed 1–5), `FRAME_WINDOW_S=1.5`, `MAX_DOWNLOAD_HEIGHT=1080`, `INLINE_IMAGE_MAX_EDGE=1024`, `JPEG_QUALITY=90`, `FRAME_RETENTION_DAYS=0` (keep forever), `GEMINI_MODEL=gemini-flash-latest` (confirm current Flash id at https://ai.google.dev/gemini-api/docs/pricing; it must support video input and Maps grounding).
- Error messages are user-readable sentences naming the platform; never return a partial result presented as complete.
- Photo slideshows / image posts → error code `unsupported_post_type`.
- The GitHub repo `NguyenVuNhan/Video-Crawler-MCP` is **public**, default branch `master`. Image: `ghcr.io/nguyenvunhan/video-crawler-mcp` (lowercase), `linux/amd64` only. Nothing secret in the repo, the image, or workflow logs; `.env`, `data/`, `config/` are git-ignored and `.dockerignore`d.

## Review Focus

1. **Same video, different link shapes** (`youtu.be/x`, `youtube.com/shorts/x?si=…`, `vt.tiktok.com/…` short link, `fb.watch/…`): must hit the same cache entry, not re-spend Gemini quota. → Task 2 tests.
2. **Video with no identifiable places** (music montage, vibes): return `places: []` plus any `general_tips` and a `warnings` entry, not an error and not invented places. → Task 7 test.
3. **Gemini timestamps outside the video** (negative, past duration, empty `moments`): clamp or skip; a place with no usable moment still returns, with `frames: []` and a warning. → Tasks 3 and 7 tests.
4. **Gemini lists the same place twice** (same name differing only in case/whitespace/diacritic-normalization form NFC vs NFD): merge into one place, union tips, keep best frames. → Task 7 test.
5. **Same URL requested twice at once** (user pastes again; Claude parallel calls): processed once; second caller waits for and gets the same result. → Task 7 test.

---

### Task 1: Project scaffold, config, models, errors

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `src/travelvid/__init__.py`, `src/travelvid/config.py`, `src/travelvid/models.py`, `src/travelvid/errors.py`
- Test: `tests/test_config.py`, `tests/test_models.py`

**Interfaces:**
- Produces:
  - `Settings` (frozen pydantic model) fields: `gemini_api_key: str`, `gemini_model: str`, `mcp_secret: str` (min 24 chars), `public_base_url: str` (no trailing slash), `allowed_hosts: list[str]`, `data_dir: Path`, `config_dir: Path`, `maps_check_default: bool`, `max_video_minutes: int`, `default_frames_per_place: int`, `frame_window_s: float`, `max_download_height: int`, `inline_image_max_edge: int`, `jpeg_quality: int`, `frame_retention_days: int`, `port: int = 8080`.
  - `load_settings(env: Mapping[str, str] = os.environ) -> Settings` — env names are the upper-case field names (`GEMINI_API_KEY`, `MCP_SECRET`, …); `ALLOWED_HOSTS` comma-separated; `cookies_path` property → `config_dir / "cookies.txt"` if it exists else `None`.
  - `models.py`:
    - `Evidence = Literal["heard","on_screen","both"]`, `Confidence = Literal["high","medium","low"]`, `Category = Literal["food","sight","stay","transport","shop","activity","other"]`
    - Gemini output: `AnalyzedPlace(name, name_evidence, confidence, uncertainty_note: str|None, category, location_hint: str|None, tips: list[str], moments: list[float])`, `VideoAnalysis(places: list[AnalyzedPlace], general_tips: list[str])`
    - Result: `Frame(t: float, url: str, path: str, quality_warning: str|None)`, `MapsInfo(status: Literal["verified","ambiguous","not_found","error"], canonical_name: str|None, address: str|None, maps_url: str|None, rating: float|None, name_mismatch: bool, note: str|None)`, `Place(name, name_evidence, confidence, uncertainty_note, category, location_hint, tips, frames: list[Frame], maps: MapsInfo|None)`, `VideoInfo(url, platform, title, uploader, duration_s: float|None)`, `ExtractionResult(video: VideoInfo, places: list[Place], general_tips: list[str], warnings: list[str], language: str, created_at: datetime)`
  - `errors.py`: `ExtractError(Exception)` with `code: str`, `message: str`. Codes: `invalid_url`, `unsupported_url`, `unsupported_post_type`, `download_blocked`, `login_required`, `video_too_long`, `gemini_rate_limited`, `gemini_blocked`, `gemini_failed`, `not_found`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py
def test_defaults_applied(): s = load_settings(MIN_ENV); assert (s.maps_check_default, s.max_video_minutes, s.default_frames_per_place, s.frame_window_s, s.max_download_height, s.inline_image_max_edge, s.jpeg_quality, s.frame_retention_days) == (False, 15, 3, 1.5, 1080, 1024, 90, 0)
def test_missing_api_key_raises(): pytest.raises(ValueError, load_settings, without(MIN_ENV, "GEMINI_API_KEY"))
def test_short_secret_rejected(): pytest.raises(ValueError, load_settings, {**MIN_ENV, "MCP_SECRET": "short"})
def test_frames_per_place_out_of_range_rejected(): pytest.raises(ValueError, load_settings, {**MIN_ENV, "DEFAULT_FRAMES_PER_PLACE": "6"})
def test_allowed_hosts_split(): assert load_settings({**MIN_ENV, "ALLOWED_HOSTS": "a.diskstation.me, a.diskstation.me:*"}).allowed_hosts == ["a.diskstation.me", "a.diskstation.me:*"]
def test_trailing_slash_stripped(): assert load_settings({**MIN_ENV, "PUBLIC_BASE_URL": "https://a.diskstation.me:8443/"}).public_base_url == "https://a.diskstation.me:8443"
# tests/test_models.py
def test_result_roundtrip_keeps_diacritics(): dumped = result.model_dump_json(); assert "Bánh Mì Huỳnh Hoa" in dumped; assert ExtractionResult.model_validate_json(dumped) == result
def test_invalid_confidence_rejected(): pytest.raises(ValidationError, AnalyzedPlace, **{**place_kwargs, "confidence": "sure"})
```
(`MIN_ENV` = the four required keys: `GEMINI_API_KEY`, `MCP_SECRET` (24+ chars), `PUBLIC_BASE_URL`, `ALLOWED_HOSTS`. pydantic's `model_dump_json` emits non-ASCII by default.)

- [ ] **Step 2: Run tests to verify they fail**
Run: `python -m pytest tests/test_config.py tests/test_models.py -v` — Expected: FAIL (ImportError).

- [ ] **Step 3: Implement** `pyproject.toml` (setuptools, `src` layout, deps above, `[project.optional-dependencies] dev = ["pytest", "pytest-asyncio", "httpx"]`, `[tool.pytest.ini_options] asyncio_mode = "auto"`, marker `live`), `.gitignore` (`.env`, `data/`, `__pycache__/`, `*.egg-info/`), `.env.example` with every setting, then `config.py`, `models.py`, `errors.py` per Interfaces.

- [ ] **Step 4: Run tests** — `pip install -e ".[dev]" && python -m pytest -v` — Expected: PASS.

- [ ] **Step 5: Commit** — `git add -A && git commit -m "feat: scaffold travelvid package with config and models"`

---

### Task 2: URL normalization and result store

**Files:**
- Create: `src/travelvid/urls.py`, `src/travelvid/store.py`
- Test: `tests/test_urls.py`, `tests/test_store.py`

**Interfaces:**
- Consumes: `ExtractionResult`, `ExtractError` (Task 1).
- Produces:
  - `NormalizedUrl(url: str, platform: Literal["youtube","tiktok","facebook","other"], key: str)` — `key` = first 16 hex chars of sha256 of `f"{platform}:{video_id}"` when an id is known, else of the normalized URL.
  - `normalize_url(raw: str, resolve: Callable[[str], str] = resolve_redirect) -> NormalizedUrl` — `resolve` follows redirects for short-link hosts only (`vt.tiktok.com`, `vm.tiktok.com`, `fb.watch`, `youtu.be` needs no network). Raises `ExtractError("invalid_url")` for non-http(s) or unparsable input.
  - `resolve_redirect(url: str) -> str` — HEAD/GET with redirects, 10 s timeout (stdlib `urllib`).
  - `ResultStore(data_dir: Path)`: `get(key) -> ExtractionResult | None`, `put(key, result) -> None` (atomic write via temp file + `os.replace`), `frames_dir(key) -> Path` (created), `frame_path(key, name) -> Path | None` (returns `None` if `name` isn't `^\d+_\d+\.jpg$` or file missing), `purge_older_than(days: int) -> int`.
  - Layout: `data_dir/results/<key>.json`, `data_dir/frames/<key>/<p>_<f>.jpg`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("raw", ["https://youtu.be/abc123XYZ_0?si=zz", "https://www.youtube.com/watch?v=abc123XYZ_0&t=30s", "https://youtube.com/shorts/abc123XYZ_0?feature=share", "https://m.youtube.com/watch?v=abc123XYZ_0"])
def test_youtube_forms_share_key(raw): assert normalize_url(raw, resolve=fail_if_called).key == normalize_url("https://www.youtube.com/watch?v=abc123XYZ_0", resolve=fail_if_called).key
def test_tiktok_short_link_resolved(): n = normalize_url("https://vt.tiktok.com/ZSabc/", resolve=lambda u: "https://www.tiktok.com/@user/video/7412345678901234567?_r=1"); assert n.platform == "tiktok" and n.key == normalize_url("https://www.tiktok.com/@other/video/7412345678901234567").key
def test_facebook_reel_and_fbwatch_share_key(): assert normalize_url("https://fb.watch/xyz/", resolve=lambda u: "https://www.facebook.com/reel/123456789").key == normalize_url("https://www.facebook.com/reel/123456789?mibextid=abc").key
def test_tracking_params_stripped_for_other(): assert normalize_url("https://vimeo.com/1?utm_source=x").url == "https://vimeo.com/1"
@pytest.mark.parametrize("raw", ["", "not a url", "ftp://x.com/a", "javascript:alert(1)"])
def test_invalid_rejected(raw): assert pytest.raises(ExtractError, normalize_url, raw).value.code == "invalid_url"
def test_put_get_roundtrip(tmp_path): s = ResultStore(tmp_path); s.put("k1", result); assert s.get("k1") == result; assert "Bánh Mì" in (tmp_path / "results/k1.json").read_text(encoding="utf-8")
def test_get_missing_returns_none(tmp_path): assert ResultStore(tmp_path).get("nope") is None
@pytest.mark.parametrize("name", ["../x.jpg", "..\\x.jpg", "a.jpg", "1_1.png", "1_1.jpg/../../etc"])
def test_frame_path_rejects_bad_names(tmp_path, name): assert ResultStore(tmp_path).frame_path("k1", name) is None
def test_purge_older_than(tmp_path): ...  # result with created_at 40 days ago is removed with its frames dir by purge_older_than(30); fresh one kept; returns 1
```

- [ ] **Step 2: Run** `python -m pytest tests/test_urls.py tests/test_store.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `urls.py` and `store.py` per Interfaces. Video ids: YouTube `v=`/`shorts/`/`youtu.be/` path (11 chars); TikTok `/video/(\d+)`; Facebook `/reel/(\d+)`, `/videos/(\d+)`, `watch/?v=(\d+)`. Drop query params `utm_*`, `si`, `feature`, `mibextid`, `_r`, `t`, `fbclid`, `igshid`.
- [ ] **Step 4: Run** same command — Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: url normalization and result store"`

---

### Task 3: Frame selection

**Files:**
- Create: `src/travelvid/frames.py`
- Test: `tests/test_frames.py` (+ `tests/conftest.py` fixture that writes a synthetic MP4 with `cv2.VideoWriter`, 10 s @ 10 fps, 320×240: seconds 0–3 sharp checkerboard, 3–4 gaussian-blurred checkerboard, 4–5 black, 5–10 sharp checkerboard shifted each frame)

**Interfaces:**
- Produces:
  - `sharpness(img: np.ndarray) -> float` — variance of Laplacian on grayscale.
  - `is_blank(img) -> bool` — mean luminance < 12 or > 243, or std < 5.
  - `PickedFrame(t: float, image: np.ndarray, score: float, quality_warning: str | None)`
  - `pick_best_frame(video_path: Path, t: float, window_s: float, duration_s: float | None) -> PickedFrame | None` — samples frames in `[t-window, t+window]` clamped to `[0, duration]` (decode with `cv2.VideoCapture`, seek by `CAP_PROP_POS_MSEC`, step ≈0.1 s); drops blank frames; returns highest sharpness. Returns `None` if `t` is outside `[0, duration]` by more than `window_s` or no frame decodes. Sets `quality_warning="Best available frame is blurry"` when the score < `BLUR_THRESHOLD = 100.0`.
  - `is_duplicate(a: np.ndarray, b: np.ndarray) -> bool` — 8×8 average-hash Hamming distance ≤ 5.
  - `save_jpeg(img, path: Path, quality: int) -> None`; `downscale_jpeg_bytes(img, max_edge: int, quality: int) -> bytes`.

- [ ] **Step 1: Write the failing tests**

```python
def test_sharp_beats_blurred(): assert sharpness(checkerboard()) > 10 * sharpness(cv2.GaussianBlur(checkerboard(), (15, 15), 0))
def test_picks_sharp_frame_near_blur(video): f = pick_best_frame(video, t=3.5, window_s=1.5, duration_s=10); assert f is not None and not (3.0 <= f.t < 5.0) and f.quality_warning is None
def test_never_picks_black(video): f = pick_best_frame(video, t=4.5, window_s=0.4, duration_s=10); assert f is None or not is_blank(f.image)
def test_only_blurry_returns_warning(blurry_video): f = pick_best_frame(blurry_video, t=1.0, window_s=0.5, duration_s=2); assert f is not None and f.quality_warning == "Best available frame is blurry"
@pytest.mark.parametrize("t", [-5.0, 99.0])
def test_out_of_range_returns_none(video, t): assert pick_best_frame(video, t=t, window_s=1.5, duration_s=10) is None
def test_edge_timestamp_clamped(video): assert pick_best_frame(video, t=10.5, window_s=1.5, duration_s=10) is not None
def test_duplicate_detection(): assert is_duplicate(checkerboard(), checkerboard()) and not is_duplicate(checkerboard(), np.zeros_like(checkerboard()))
def test_downscale_respects_max_edge(): img = cv2.imdecode(np.frombuffer(downscale_jpeg_bytes(np.zeros((2000, 1000, 3), np.uint8) + 128, 1024, 90), np.uint8), 1); assert max(img.shape[:2]) == 1024
```

- [ ] **Step 2: Run** `python -m pytest tests/test_frames.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `frames.py` per Interfaces.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: sharp frame selection"`

---

### Task 4: Downloader

**Files:**
- Create: `src/travelvid/downloader.py`
- Test: `tests/test_downloader.py`

**Interfaces:**
- Consumes: `NormalizedUrl`, `ExtractError`, `Settings`.
- Produces:
  - `DownloadedVideo(path: Path, title: str | None, uploader: str | None, description: str | None, duration_s: float | None)`
  - `Downloader(settings: Settings, ydl_factory: Callable[[dict], YoutubeDLLike] = yt_dlp.YoutubeDL)` with `download(url: NormalizedUrl, workdir: Path) -> DownloadedVideo`.
  - Behaviour: first `extract_info(url, download=False)`; if info is a slideshow (`_type == "playlist"` for a single post, no video formats, or TikTok `/photo/` URL) → `ExtractError("unsupported_post_type", "This <platform> post is a photo slideshow; only videos are supported for now.")`; if `duration > max_video_minutes*60` → `video_too_long`; then download with options `format = f"bv*[height<={max_download_height}]+ba/b[height<={max_download_height}]/b"`, `merge_output_format="mp4"`, `outtmpl=str(workdir/"video.%(ext)s")`, `cookiefile=settings.cookies_path` when set, `quiet=True`, `noplaylist=True`.
  - Error mapping from `yt_dlp.utils.DownloadError` message (case-insensitive): contains `login`/`sign in`/`cookies`/`private` → `login_required` ("<Platform> wants a login for this video; export fresh cookies to /config/cookies.txt."); `unsupported url` → `unsupported_url`; anything else → `download_blocked` ("<Platform> blocked the download. Restart the container to update the downloader, or refresh cookies.").

- [ ] **Step 1: Write the failing tests** (fake `ydl_factory` records options and returns canned info / raises)

```python
def test_download_returns_metadata(tmp_path): v = Downloader(settings, fake_ok(info={"title": "Hà Nội 48h", "uploader": "u", "description": "d", "duration": 74.0})).download(yt_url, tmp_path); assert (v.title, v.duration_s) == ("Hà Nội 48h", 74.0) and v.path.exists()
def test_format_caps_height(tmp_path): opts = run_and_capture_opts(); assert "height<=1080" in opts["format"] and opts["merge_output_format"] == "mp4"
def test_cookies_used_when_present(tmp_path): assert run_and_capture_opts(cookies=True)["cookiefile"].endswith("cookies.txt")
def test_too_long_rejected_before_download(tmp_path): e = pytest.raises(ExtractError, ...duration=16*60).value; assert e.code == "video_too_long" and fake.downloaded is False
def test_slideshow_rejected(tmp_path): assert pytest.raises(ExtractError, ...tiktok photo info).value.code == "unsupported_post_type"
@pytest.mark.parametrize("msg,code", [("ERROR: [facebook] This video is only available for registered users. Use --cookies", "login_required"), ("ERROR: Unsupported URL: https://x", "unsupported_url"), ("ERROR: [TikTok] Unable to extract webpage video data", "download_blocked"), ("ERROR: [facebook] Cannot parse data", "download_blocked")])
def test_error_mapping(tmp_path, msg, code): e = pytest.raises(ExtractError, ...raises DownloadError(msg)).value; assert e.code == code and e.message[0].isupper()
```

- [ ] **Step 2: Run** `python -m pytest tests/test_downloader.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `downloader.py` per Interfaces; locate the produced file with `workdir.glob("video.*")`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: yt-dlp downloader with error mapping"`

---

### Task 5: Gemini video analyzer

**Files:**
- Create: `src/travelvid/analyzer.py`, `src/travelvid/prompts.py`
- Test: `tests/test_analyzer.py`

**Interfaces:**
- Consumes: `DownloadedVideo`, `VideoAnalysis`, `AnalyzedPlace`, `ExtractError`, `Settings`.
- Produces:
  - `class Analyzer(Protocol): def analyze(self, video: DownloadedVideo, language: str) -> VideoAnalysis`
  - `GeminiAnalyzer(settings: Settings, client: genai.Client | None = None, sleep: Callable[[float], None] = time.sleep)`
  - `prompts.ANALYZE_PROMPT: str` (format fields `{language}`, `{title}`, `{uploader}`, `{description}`).
  - Behaviour: `client.files.upload(file=video.path)`; poll `client.files.get(name=...)` every 2 s until state `ACTIVE` (timeout 120 s → `gemini_failed`; state `FAILED` → `gemini_failed`); `client.models.generate_content(model=settings.gemini_model, contents=[file, prompt], config=GenerateContentConfig(response_mime_type="application/json", response_schema=VideoAnalysis, temperature=0.2))`; use `.parsed`. Delete the uploaded file in `finally` (ignore delete errors). HTTP 429 / `RESOURCE_EXHAUSTED` → retry after 5 s and 15 s, then `ExtractError("gemini_rate_limited", "Gemini free-tier limit reached, try again in a minute.")`. Safety block / empty candidates → `gemini_blocked`. Other API errors → `gemini_failed`.
  - Post-validation (enforces the never-invent rule even if the model ignores the prompt): any place with `confidence == "low"` and empty `uncertainty_note` gets `uncertainty_note = "Name not clearly heard or shown; please double-check."`; `moments` sorted and deduplicated.
- Prompt must state, in this order: role (travel researcher), extract every distinct place a traveller could visit/eat/stay/use; name exactly as spoken or written, prefer on-screen spelling, keep Vietnamese diacritics, never guess or complete a name — if unsure set confidence low and explain in `uncertainty_note`; `name_evidence` meaning; tips concise, prices with currency as stated, written in `{language}`; `moments` = seconds where the place is clearly visible, preferring shots without large text overlays, up to 5; non-place advice goes to `general_tips`; video metadata (title/uploader/description) as context only, not as proof of a place.

- [ ] **Step 1: Write the failing tests** (fake client object with `files.upload/get/delete` and `models.generate_content`)

```python
def test_returns_parsed_analysis(): assert GeminiAnalyzer(s, fake(parsed=ANALYSIS)).analyze(video, "vi") == ANALYSIS
def test_prompt_contains_language_and_metadata(): fake = ...; GeminiAnalyzer(s, fake).analyze(video, "vi"); p = fake.last_prompt; assert "vi" in p and video.title in p and "diacritics" in p
def test_uses_schema_and_model(): cfg = fake.last_config; assert cfg.response_schema is VideoAnalysis and fake.last_model == s.gemini_model
def test_waits_for_active(): fake = fake(states=["PROCESSING", "PROCESSING", "ACTIVE"]); GeminiAnalyzer(s, fake, sleep=noop).analyze(video, "en"); assert fake.get_calls == 3
def test_uploaded_file_deleted_on_error(): fake = fake(generate_raises=ServerError); pytest.raises(ExtractError, ...); assert fake.deleted
def test_rate_limit_retries_then_errors(): sleeps = []; e = pytest.raises(ExtractError, GeminiAnalyzer(s, fake(always_429=True), sleep=sleeps.append).analyze, video, "en").value; assert e.code == "gemini_rate_limited" and sleeps == [5, 15]
def test_rate_limit_recovers(): assert GeminiAnalyzer(s, fake(fail_429_times=1, parsed=ANALYSIS), sleep=noop).analyze(video, "en") == ANALYSIS
def test_blocked_maps_to_gemini_blocked(): assert ...code == "gemini_blocked"
def test_low_confidence_gets_note(): r = analyze_with(place(confidence="low", uncertainty_note=None)); assert r.places[0].uncertainty_note
```

- [ ] **Step 2: Run** `python -m pytest tests/test_analyzer.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `prompts.py` and `analyzer.py` per Interfaces. Check the exact `google-genai` exception classes for 429 (`genai.errors.ClientError` with `.code == 429`) against the installed version.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: gemini video analyzer"`

---

### Task 6: Maps verifier

**Files:**
- Create: `src/travelvid/maps.py`
- Create: `src/travelvid/retry.py`
- Modify: `src/travelvid/prompts.py` (add `MAPS_PROMPT`), `src/travelvid/analyzer.py` (use `retry.with_rate_limit_retry`)
- Test: `tests/test_maps.py`

**Interfaces:**
- Consumes: `Place` / `AnalyzedPlace` fields `name`, `location_hint`, `category`; `MapsInfo`; `Settings`.
- Produces:
  - `class MapsVerifier(Protocol): def verify(self, name: str, location_hint: str | None, category: str) -> MapsInfo`
  - `GeminiMapsVerifier(settings, client=None, sleep=time.sleep)` — `generate_content` with `tools=[types.Tool(google_maps=types.GoogleMaps())]` (no response_schema; grounding and schema may not combine). `MAPS_PROMPT` asks for one line of JSON `{"status","canonical_name","address","rating"}`; parse the first `{...}` in `.text`. `maps_url` comes from the first grounding chunk's `maps.uri` in `candidates[0].grounding_metadata`, else `None`. Unparsable text → `status="error"`, `note="Maps check returned an unreadable answer."`.
  - `name_mismatch = normalize(name) != normalize(canonical_name)` where `normalize` = NFC, casefold, collapse whitespace. A mismatch is reported, the video's name is never replaced.
  - Errors never raise: 429 after the same retries as Task 5 → `status="error"`, `note="Google Maps check limit reached."`; other errors → `status="error"` with a short note.

- [ ] **Step 1: Write the failing tests**

```python
def test_verified_with_url(): i = GeminiMapsVerifier(s, fake(text='{"status":"verified","canonical_name":"Bánh Mì Huỳnh Hoa","address":"26 Lê Thị Riêng, Q1","rating":4.4}', maps_uri="https://maps.google.com/?cid=1")).verify("Bánh Mì Huỳnh Hoa", "Q1, HCMC", "food"); assert (i.status, i.maps_url, i.name_mismatch) == ("verified", "https://maps.google.com/?cid=1", False)
def test_mismatch_flagged(): assert verify_with(canonical="Bánh Mì Huynh Hoa", asked="Banh Mi Huynh Hoa 2").name_mismatch is True
def test_case_and_nfd_not_mismatch(): assert verify_with(canonical="Phở Thìn", asked=unicodedata.normalize("NFD", "phở thìn")).name_mismatch is False
def test_unparsable_is_error_not_raise(): assert verify_with(text="sorry").status == "error"
def test_rate_limit_is_error_not_raise(): assert verify_with(always_429=True).note == "Google Maps check limit reached."
def test_uses_maps_tool(): assert fake.last_config.tools[0].google_maps is not None
```

- [ ] **Step 2: Run** `python -m pytest tests/test_maps.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `maps.py` per Interfaces; share the 429 retry helper with `analyzer.py` by moving it to `src/travelvid/retry.py` (`with_rate_limit_retry(fn, sleep) -> T`, delays `(5, 15)`, re-raises the last 429).
- [ ] **Step 4: Run** `python -m pytest -v` — Expected: PASS (Task 5 tests still green).
- [ ] **Step 5: Commit** — `git commit -m "feat: optional google maps verification"`

---

### Task 7: Pipeline

**Files:**
- Create: `src/travelvid/pipeline.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `Pipeline(settings, store: ResultStore, downloader: Downloader, analyzer: Analyzer, maps: MapsVerifier, normalize: Callable[[str], NormalizedUrl] = normalize_url, workroot: Path | None = None)`
  - `async extract(url: str, language: str = "en", verify_on_maps: bool | None = None, frames_per_place: int | None = None) -> ExtractionResult` — `None` means use settings defaults; `frames_per_place` clamped to 1–5.
  - `async verify_maps(url: str) -> ExtractionResult` — requires a cached result (`ExtractError("not_found", "I haven't processed this video yet; extract it first.")`); fills `maps` for places where it is `None` or `status == "error"`; saves.
  - `async get(url: str) -> ExtractionResult` — cached or `not_found`.
  - `frame_url(key, name) -> str` = `f"{public_base_url}/mcp/{mcp_secret}/frames/{key}/{name}"`.
  - Blocking stages (download, analyze, frame picking, maps) run via `asyncio.to_thread`. A per-key `asyncio.Lock` (dict of locks) wraps the whole extract, and the cache is re-checked inside the lock.
- Algorithm (the part tests don't fully determine):
  1. Normalize → cache hit returns immediately (if `verify_on_maps` is requested and cached places lack `maps`, run the Maps step on the cached result and save).
  2. `workdir = tempfile.mkdtemp(dir=workroot)`; download; analyze; always `shutil.rmtree(workdir)` in `finally`.
  3. Merge duplicate places: key = NFC + casefold + collapsed whitespace of `name`; keep the first occurrence's fields, union `tips` (order kept, exact dupes dropped), union `moments`, keep the higher confidence.
  4. Per place: for each moment in order, `pick_best_frame`; skip `None` and frames that `is_duplicate` any already kept for this place; stop at `frames_per_place`. Save as `<place_idx>_<frame_idx>.jpg`. If none: `frames=[]` and add warning `"No usable screenshot for '<name>'."`.
  5. If `places` is empty: warning `"No specific places were identified in this video."`.
  6. Maps per place if enabled. Build `ExtractionResult(created_at=now UTC)`, `store.put`, return.

- [ ] **Step 1: Write the failing tests** (fakes for downloader/analyzer/maps; real `ResultStore(tmp_path)`; synthetic video fixture from Task 3)

```python
async def test_end_to_end_with_fakes(p): r = await p.extract(URL, "vi"); assert r.places[0].name == "Bánh Mì Huỳnh Hoa" and 1 <= len(r.places[0].frames) <= 3 and r.places[0].frames[0].url.startswith(f"{BASE}/mcp/{SECRET}/frames/") and r.places[0].maps is None
async def test_cache_hit_skips_work(p): await p.extract(URL); await p.extract(SAME_VIDEO_OTHER_FORM); assert fake_downloader.calls == 1 and fake_analyzer.calls == 1
async def test_concurrent_same_url_processed_once(p): a, b = await asyncio.gather(p.extract(URL), p.extract(URL)); assert a == b and fake_downloader.calls == 1
async def test_workdir_removed_on_success_and_failure(p, tmp_path): ...; assert not any(workroot.iterdir())
async def test_no_places_warns(p_with(analysis=VideoAnalysis(places=[], general_tips=["Go early"]))): r = await p.extract(URL); assert r.places == [] and r.general_tips == ["Go early"] and "No specific places" in r.warnings[0]
async def test_bad_moments_give_empty_frames_and_warning(p_with(place(moments=[-3.0, 999.0]))): r = await p.extract(URL); assert r.places[0].frames == [] and any("No usable screenshot" in w for w in r.warnings)
async def test_duplicate_places_merged(p_with(places=[place("Phở Thìn", tips=["a"]), place(unicodedata.normalize("NFD", "phở  thìn"), tips=["b", "a"])])): r = await p.extract(URL); assert len(r.places) == 1 and r.places[0].tips == ["a", "b"]
async def test_frames_per_place_clamped(p): assert len((await p.extract(URL, frames_per_place=9)).places[0].frames) <= 5
async def test_maps_default_from_settings(p_maps_default_true): assert (await p.extract(URL)).places[0].maps.status == "verified"
async def test_verify_maps_after_the_fact(p): await p.extract(URL); r = await p.verify_maps(URL); assert r.places[0].maps is not None and fake_analyzer.calls == 1
async def test_verify_maps_without_extract_not_found(p):
    with pytest.raises(ExtractError) as e: await p.verify_maps(URL)
    assert e.value.code == "not_found"
async def test_errors_propagate_and_nothing_cached(p_with(download_raises=ExtractError("download_blocked", "TikTok blocked the download."))): with pytest.raises(ExtractError): await p.extract(URL); assert p.store.get(KEY) is None
```

- [ ] **Step 2: Run** `python -m pytest tests/test_pipeline.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `pipeline.py` per Interfaces and Algorithm.
- [ ] **Step 4: Run** `python -m pytest -v` — Expected: PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: extraction pipeline with caching and dedupe"`

---

### Task 8: MCP server, auth, frame route

**Files:**
- Create: `src/travelvid/server.py`, `src/travelvid/__main__.py`
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `Pipeline`, `Settings`, `ResultStore`, `frames.downscale_jpeg_bytes`, `ExtractError`.
- Produces:
  - `build_app(settings: Settings, pipeline: Pipeline) -> Starlette`. Routes, in order: `GET /mcp/{secret}/frames/{key}/{name}` (serves `store.frame_path`, `image/jpeg`, 404 if `None`), `Mount(f"/mcp/{settings.mcp_secret}", app=mcp.streamable_http_app(streamable_http_path="/", transport_security=TransportSecuritySettings(allowed_hosts=settings.allowed_hosts)))`, `GET /healthz` → `ok`. Any other path → 404 (wrong secret = 404, never 401, so the endpoint's existence isn't revealed). Frame route compares the secret with `hmac.compare_digest`. Lifespan enters `mcp.session_manager.run()` and calls `store.purge_older_than` once at start when retention > 0.
  - Tools (names and parameter names exact; descriptions are what Claude sees, keep them as written):
    - `extract_travel_video(url: str, language: str = "en", verify_on_maps: bool | None = None, frames_per_place: int | None = None)` — description: "Extract the places, tips and screenshots from a travel video (YouTube, TikTok, Facebook and more). Pass `language` as the language the user is chatting in (e.g. 'vi', 'en'). Set `verify_on_maps` true when the user asks to check places on Google Maps. Call once per link."
    - `verify_places_on_maps(url: str)` — "Check the places from an already-extracted video on Google Maps."
    - `get_video_result(url: str)` — "Return the saved result for a video extracted earlier."
  - `render_result(result: ExtractionResult, settings, store) -> list[TextContent | ImageContent]`: first block = `TextContent` with the result JSON (`model_dump_json(indent=1)`; `path` fields excluded); then one `ImageContent` per frame (downscaled to `inline_image_max_edge`, JPEG), each preceded by a short `TextContent` caption `"<place name> @ <t>s"`. Cap inline images at 12 per call; if more, add a note that the rest are available via their links.
  - `ExtractError` → tool result with `isError=True` and the error's `message` as text (use the SDK's tool-error mechanism: raise `ToolError(message)` if available, else return `CallToolResult(isError=True, ...)`).
  - `__main__.py`: `load_settings()`, wire real `Downloader`, `GeminiAnalyzer`, `GeminiMapsVerifier`, `ResultStore`, `Pipeline`; `uvicorn.run(app, host="0.0.0.0", port=settings.port, proxy_headers=True, forwarded_allow_ips="*", timeout_keep_alive=75)`.

- [ ] **Step 1: Write the failing tests** (`httpx.AsyncClient` with ASGI transport for HTTP; call tool handlers through the SDK's in-memory client session (`mcp.shared.memory.create_connected_server_and_client_session` or the v2 equivalent) with a fake pipeline)

```python
async def test_wrong_secret_404(client): assert (await client.post("/mcp/wrong-secret/", json={})).status_code == 404
async def test_frame_served_with_secret(client, saved_frame): r = await client.get(f"/mcp/{SECRET}/frames/{KEY}/0_0.jpg"); assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
async def test_frame_wrong_secret_404(client): assert (await client.get(f"/mcp/nope/frames/{KEY}/0_0.jpg")).status_code == 404
async def test_frame_traversal_404(client): assert (await client.get(f"/mcp/{SECRET}/frames/{KEY}/..%2F..%2Fresults%2F{KEY}.json")).status_code == 404
async def test_healthz(client): assert (await client.get("/healthz")).text == "ok"
async def test_tools_listed(session): assert {t.name for t in (await session.list_tools()).tools} == {"extract_travel_video", "verify_places_on_maps", "get_video_result"}
async def test_extract_returns_json_then_images(session): r = await session.call_tool("extract_travel_video", {"url": URL, "language": "vi"}); assert r.content[0].type == "text" and json.loads(r.content[0].text)["places"][0]["name"] == "Bánh Mì Huỳnh Hoa" and any(c.type == "image" for c in r.content) and "path" not in r.content[0].text
async def test_inline_images_capped(session_with_20_frames): r = ...; assert sum(c.type == "image" for c in r.content) == 12
async def test_extract_error_is_tool_error(session_failing): r = await session.call_tool("extract_travel_video", {"url": URL}); assert r.isError and "TikTok blocked" in r.content[0].text
```

- [ ] **Step 2: Run** `python -m pytest tests/test_server.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `server.py` and `__main__.py` per Interfaces (MCP SDK mount + lifespan pattern: build routes at module/app-build time, touch `mcp.session_manager` only inside lifespan).
- [ ] **Step 4: Run** `python -m pytest -v` — Expected: PASS.
- [ ] **Step 5: Manual local check**: `cp .env.example .env` (fill real Gemini key, `PUBLIC_BASE_URL=http://localhost:8080`, `ALLOWED_HOSTS=localhost:*,127.0.0.1:*`), `python -m travelvid`, then `npx @modelcontextprotocol/inspector` against `http://localhost:8080/mcp/<secret>/` and call `extract_travel_video` on one short public YouTube Short. Expected: places + images returned. Record the wall-clock time in the commit message body (needed for the spec's §6.4 sync-vs-poll decision; if it exceeds 50 s for a <5 min clip, stop and raise it with the planner).
- [ ] **Step 6: Commit** — `git commit -m "feat: MCP server with secret-path auth and frame route"`

---

### Task 9: Docker packaging, live smoke tests, setup guide

**Files:**
- Create: `Dockerfile`, `.dockerignore` (`.git`, `.env`, `data/`, `config/`, `tests/`, `docs/`), `docker/entrypoint.sh`, `docker-compose.yml`, `README.md`, `tests/test_live.py`
- Test: `tests/test_live.py` (marker `live`, skipped unless `TRAVELVID_LIVE=1`)

**Interfaces:**
- Consumes: `python -m travelvid`, `Settings` env names.
- Produces:
  - `Dockerfile`: `python:3.12-slim`, `apt-get install ffmpeg`, non-root user `app` (uid 1026 default, overridable build arg), `pip install .`, `ENTRYPOINT ["/entrypoint.sh"]`, `EXPOSE 8080`, `HEALTHCHECK` on `/healthz`.
  - `entrypoint.sh`: if `YTDLP_AUTO_UPDATE` (default `nightly`) is not `off`, run `pip install --no-cache-dir -U --pre "yt-dlp[default]"` (for `nightly`) or `-U "yt-dlp[default]"` (for `stable`); continue on failure with a logged warning; then `exec python -m travelvid`.
  - `docker-compose.yml`: one service `travelvid`, `image: ghcr.io/nguyenvunhan/video-crawler-mcp:latest`, `env_file: .env`, volumes `./data:/data`, `./config:/config`, port `8080:8080`, `restart: unless-stopped`, platform `linux/amd64`.
  - `README.md` sections: what it does; DS224+ setup with Container Manager (project from compose); DSM reverse-proxy rule (Control Panel → Login Portal → Advanced → Reverse Proxy: source `HTTPS <name>.diskstation.me:<port>` → destination `HTTP localhost:8080`; custom header WebSocket not needed; raise proxy read timeout to 300 s); certificate assignment; router forwarding of `<port>`; keep DSM on 5001; adding the custom connector on claude.ai (Settings → Connectors → Add custom connector → URL `https://<name>.diskstation.me:<port>/mcp/<secret>/`), then using it in the phone app; exporting `cookies.txt` (Netscape format) into `config/`; free-tier note ("Google may use content sent on the free tier to improve its products"); updating yt-dlp = restart container; Gemini app bonus (add at gemini.google.com → Settings → Connected apps → custom app; may be limited by region/language/account; OAuth may be required — unsupported for now); troubleshooting table for every `ExtractError` code.

- [ ] **Step 1: Write the live smoke tests**

```python
pytestmark = [pytest.mark.live, pytest.mark.skipif(os.environ.get("TRAVELVID_LIVE") != "1", reason="live")]
@pytest.mark.parametrize("env_var", ["LIVE_YOUTUBE_URL", "LIVE_TIKTOK_URL", "LIVE_FACEBOOK_URL"])
async def test_live_extract(env_var, real_pipeline): url = os.environ.get(env_var) or pytest.skip(f"{env_var} unset"); r = await real_pipeline.extract(url, "en"); assert r.places and all(p.name.strip() for p in r.places) and any(p.frames for p in r.places)
```

- [ ] **Step 2: Verify they are skipped by default** — `python -m pytest -v` — Expected: all prior tests PASS, `test_live.py` SKIPPED.
- [ ] **Step 3: Write** `Dockerfile`, `entrypoint.sh` (LF line endings; add `*.sh text eol=lf` to `.gitattributes`), `docker-compose.yml`, `README.md` per Interfaces.
- [ ] **Step 4: Verify the image builds and starts** — `docker build -t travelvid . && docker run --rm -d --name tv -p 8080:8080 --env-file .env travelvid && sleep 20 && curl -fsS localhost:8080/healthz; docker logs tv | tail -20; docker stop tv` — Expected: `ok`, and the log shows the yt-dlp update line. (If Docker isn't available on the dev machine, report that and skip; the planner verifies on the NAS.)
- [ ] **Step 5: Commit** — `git commit -m "feat: docker packaging, live smoke tests and setup guide"`

---

### Task 10: CI and container release to GHCR

**Files:**
- Create: `.github/workflows/ci.yml`, `.github/workflows/release.yml`
- Modify: `Dockerfile` (OCI labels), `README.md` (install from GHCR, how to release)

**Interfaces:**
- Consumes: `pip install -e ".[dev]"`, `python -m pytest`, `Dockerfile` from Task 9.
- Produces:
  - `ci.yml`: on `pull_request` and `push` to `master`; `ubuntu-latest`; Python 3.12; install `ffmpeg`; `pip install -e ".[dev]"`; `python -m pytest -v` (live tests stay skipped: no `TRAVELVID_LIVE`). Permissions `contents: read`.
  - `release.yml`: on `push` of tags `v*` and of branch `master`. Job `test` = same steps as CI (reuse via `workflow_call` from `ci.yml`, or duplicate the steps: implementer's choice). Job `image` with `needs: test`, permissions `contents: read`, `packages: write`; login to `ghcr.io` with `${{ github.actor }}` / `${{ secrets.GITHUB_TOKEN }}`; metadata-action `images: ghcr.io/nguyenvunhan/video-crawler-mcp`, tags:
    ```yaml
    type=semver,pattern={{version}}
    type=semver,pattern={{major}}.{{minor}}
    type=raw,value=edge,enable={{is_default_branch}}
    type=sha
    ```
    (`latest` comes automatically from the semver rules on a tag push; `flavor: latest=auto`.) build-push-action with `platforms: linux/amd64`, `push: true`, the meta tags and labels, `cache-from: type=gha`, `cache-to: type=gha,mode=max`.
  - `Dockerfile` labels: `org.opencontainers.image.source=https://github.com/NguyenVuNhan/Video-Crawler-MCP` (links the package to the repo), `org.opencontainers.image.description`, `org.opencontainers.image.licenses` only if a LICENSE exists.
  - README: "Install" section using `docker compose pull && docker compose up -d` (Container Manager: Project → Build → pulls the image); "Updating" (pull `latest` again; yt-dlp also self-updates on restart); "Releasing" (`git tag v0.1.0 && git push origin v0.1.0`).

- [ ] **Step 1: Lint the workflows** — `pip install actionlint-py && actionlint` (or the actionlint binary). Expected: no errors. If unavailable, say so.
- [ ] **Step 2: Write** `ci.yml`, `release.yml`, Dockerfile labels and README sections per Interfaces.
- [ ] **Step 3: Verify locally** — `actionlint` passes; `docker build -t travelvid .` still succeeds and `docker inspect travelvid --format '{{ index .Config.Labels "org.opencontainers.image.source" }}'` prints the repo URL.
- [ ] **Step 4: Commit** — `git commit -m "ci: test workflow and GHCR release"`

---

## After the plan (planner, not an implementer task)

- Push the branch, open a PR to `master`, confirm `ci.yml` is green; merge; confirm `release.yml` publishes `edge`.
- Tag `v0.1.0`; confirm GHCR shows `0.1.0`, `0.1`, `latest`. One-time: in the package settings on GitHub, set visibility to **Public** if it isn't already, then verify `docker logout ghcr.io; docker pull ghcr.io/nguyenvunhan/video-crawler-mcp:latest` works without credentials.

- Run `TRAVELVID_LIVE=1` smoke tests with one Vietnamese TikTok and one English YouTube Short.
- Deploy on the DS224+, set up reverse proxy + port forward, add the claude.ai connector, and run the spec's manual phone acceptance: names correct, screenshots sharp, links open, inline images shown or not (record which).
