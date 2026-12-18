# Video Crawler MCP (travelvid)

A self-hosted **remote MCP server** that turns a travel video link (YouTube, TikTok, Facebook and anything else yt-dlp supports) into:

- the **places** mentioned, spelled as in the video, with evidence (heard / on screen) and a confidence level
- the **tips** for each place (prices, timing, warnings), in the language you chat in
- a few **sharp screenshots** of each spot
- optionally, a **Google Maps check** for each place (canonical name, address, Maps link)

It is built to run on a Synology NAS (tested target: DS224+) and to be used from the **Claude mobile app** through a custom connector. Video understanding is done by the Gemini API.

## Tools exposed to Claude

| Tool | What it does |
|------|--------------|
| `extract_travel_video(url, language, verify_on_maps, frames_per_place)` | Process one link. Results are cached, so asking again is instant. |
| `verify_places_on_maps(url)` | Run the Google Maps check on a video you already extracted. |
| `get_video_result(url)` | Return a saved result. |

Only videos are supported. Photo slideshows and image albums return a clear "unsupported post type" message.

## Install on a Synology DS224+

You need: a Gemini API key (https://aistudio.google.com) and your Synology DDNS hostname (`<name>.diskstation.me`). Synology DDNS answers for any subdomain, so the app gets its own address, `travelvid.<name>.diskstation.me`, on the normal HTTPS port.

1. **Create a folder** on the NAS, e.g. `/volume1/docker/travelvid`, with sub-folders `data` and `config`.
2. **Copy** `docker-compose.yml` and `.env.example` from this repo into it. Rename `.env.example` to `.env` and fill in:
   - `GEMINI_API_KEY`
   - `MCP_SECRET`: a long random string of letters and digits (at least 24). It is part of the connector URL, so treat it like a password; avoid symbols such as `%`, `<` or `^`, which break in URLs.
   - `PUBLIC_BASE_URL`: `https://travelvid.<name>.diskstation.me`
   - `ALLOWED_HOSTS`: `travelvid.<name>.diskstation.me`
   - Leave `PORT=8080`. To use another NAS port, change only the left side of `ports` in `docker-compose.yml` (e.g. `"9000:8080"`).
3. **Container Manager → Project → Create**, point it at the folder, use the existing `docker-compose.yml`. It pulls `ghcr.io/nguyenvunhan/video-crawler-mcp:latest` (or the tag in `TRAVELVID_TAG`) and starts a small `watchtower` container that keeps it updated (see Updating). Check `http://<nas-ip>:8080/healthz` shows `ok`.
4. **Reverse proxy**: Control Panel → Login Portal → Advanced → Reverse Proxy → Create.
   - Source: `HTTPS`, hostname `travelvid.<name>.diskstation.me`, port `443`.
   - Destination: `HTTP`, `localhost`, `8080` (the left side of `ports`).
   - Under Advanced Settings, raise the proxy timeouts to 300 seconds.
5. **Certificate**: Control Panel → Security → Certificate → Add → Let's Encrypt for `travelvid.<name>.diskstation.me`, then under Settings assign it to the new reverse-proxy entry.
6. **Router**: forward TCP `443` (and `80`, needed for Let's Encrypt renewal) to the NAS.
7. Check from your phone on mobile data: `https://travelvid.<name>.diskstation.me/healthz` should show `ok`.

**Memory**: the compose file caps the app at 768 MB (`mem_limit`). A 3-minute 1080p clip peaked at about 275 MB in testing. If RAM is very tight, lower `MAX_DOWNLOAD_HEIGHT` to `720`; screenshots get a little less sharp. The app needs no GPU: video understanding runs on Google's servers.

## Connect it to Claude

On claude.ai (web, once): **Settings → Connectors → Add custom connector**, URL:

```
https://travelvid.<name>.diskstation.me/mcp/<MCP_SECRET>/
```

It then works in the Claude mobile app too. Paste a video link and ask, for example, "What places and tips are in this video?" or "Check these on Maps".

### Gemini app (bonus, not guaranteed)

Recent reports say the Gemini app accepts custom MCP servers added at gemini.google.com → Settings → Connected apps → Add a custom app, after which they work on the phone. This may be limited by account type, region and language, and Google may require OAuth, which this server does not support yet.

## Private or login-only videos (cookies)

Some Facebook and TikTok videos need a logged-in session. Export your browser cookies in **Netscape format** (e.g. with a "Get cookies.txt" browser extension) and save them as `config/cookies.txt`. They are used automatically. Cookies are sensitive: never commit them.

## Updating

- **App (automatic)**: the compose project includes a `watchtower` service that checks GHCR every day at 04:00 (`WATCHTOWER_SCHEDULE`, 6-field cron, in `TZ`) and restarts `travelvid` on the new image, then removes the old one. It only touches containers labelled `com.centurylinklabs.watchtower.enable=true`, so your other containers on the NAS are left alone. It needs access to the Docker socket (`/var/run/docker.sock`), which gives it control over Docker on the NAS; remove the `watchtower` service if you prefer to update by hand.
- **Which releases**: `TRAVELVID_TAG=latest` (default) follows version tags; `TRAVELVID_TAG=edge` follows every merge to `master`.
- **App (manual)**: in Container Manager, pull the image again and restart the project (or `docker compose pull && docker compose up -d`).
- **Downloader**: yt-dlp updates itself every time the container starts (`YTDLP_AUTO_UPDATE=nightly`, or `stable`, or `off`). When TikTok or Facebook downloads break, a restart usually fixes it.

## Settings

All settings are environment variables in `.env`; see `.env.example` for the full list and defaults. Notable ones:

| Variable | Default | Meaning |
|----------|---------|---------|
| `GEMINI_MODEL` | `gemini-3.8-flash` | Model used for video analysis and Maps checks |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.5-flash-lite` | Used when the main model is still overloaded after two retries, or no longer exists. Faster but less detailed. Empty disables it. |
| `MAPS_CHECK_DEFAULT` | `false` | Run the Maps check unless the request says otherwise |
| `DEFAULT_FRAMES_PER_PLACE` | `3` | Screenshots per place (1–5) |
| `MAX_VIDEO_MINUTES` | `15` | Longer videos are refused |
| `FRAME_RETENTION_DAYS` | `0` | Delete results older than this many days (0 = keep forever) |

### Costs and privacy

On the Gemini **free tier** there are tight rate limits (you will see "Gemini free-tier limit reached, try again in a minute") and **Google may use content sent on the free tier to improve its products**. Google Maps grounding has its own free allowance; check current pricing at https://ai.google.dev/gemini-api/docs/pricing.

## Troubleshooting

| Message / code | What to do |
|----------------|-----------|
| `invalid_url` | The text isn't a http(s) link. |
| `unsupported_url` | yt-dlp doesn't know this site. |
| `unsupported_post_type` | It's a photo slideshow or album; only videos are supported. |
| `login_required` | Export fresh cookies to `config/cookies.txt`. |
| `download_blocked` | The site blocked the download. Restart the container (updates yt-dlp), refresh cookies, try again later. |
| `video_too_long` | Raise `MAX_VIDEO_MINUTES` or use a shorter clip. |
| `gemini_rate_limited` | Free-tier limit; wait a minute. |
| `gemini_blocked` | Gemini refused or returned nothing for this video. |
| `gemini_failed` | Gemini error; check the API key and model name, then retry. "Gemini is overloaded" means both models were busy; wait a few minutes. |
| `not_found` | Extract the video first. |
| `/healthz` gives "connection reset" | `PORT` in `.env` doesn't match the right side of `ports` (should be `8080`), or the container is restarting; check its log. |
| Connector can't connect, HTTP 421 | `ALLOWED_HOSTS` doesn't match the hostname in the URL. |
| Connector can't connect, HTTP 404 | The secret in the URL doesn't match `MCP_SECRET`, or the trailing `/` is missing. |

## Development

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv -e ".[dev]"
.venv/Scripts/python -m pytest          # Windows; use .venv/bin/python elsewhere
```

Live smoke tests (real downloads + real Gemini calls) are skipped unless enabled:

```bash
TRAVELVID_LIVE=1 GEMINI_API_KEY=... LIVE_YOUTUBE_URL=... LIVE_TIKTOK_URL=... python -m pytest tests/test_live.py -v
```

Run locally: copy `.env.example` to `.env`, set `PUBLIC_BASE_URL=http://localhost:8080` and `ALLOWED_HOSTS=localhost:*,127.0.0.1:*`, export the variables, then `python -m travelvid`. Requires `ffmpeg` on PATH for downloads that need merging.

## Releasing

CI runs the tests on every pull request and push to `master`. Pushes to `master` publish `ghcr.io/nguyenvunhan/video-crawler-mcp:edge`. A version tag publishes `X.Y.Z`, `X.Y` and `latest`:

```bash
git tag v0.1.0 && git push origin v0.1.0
```

The first time the package is published, make sure its visibility is **Public** in the package settings on GitHub so the NAS can pull it without logging in.
