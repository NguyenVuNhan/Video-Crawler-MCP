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

You need: a Gemini API key (https://aistudio.google.com), a free Cloudflare account, and a domain whose DNS is on Cloudflare (Cloudflare Registrar sells domains at cost, about $10/year). The examples use `travelvid.example.com`.

The app is published through a **Cloudflare Tunnel**: the `cloudflared` container dials out to Cloudflare, so you need no router port forwarding, no DSM reverse proxy and no certificate setup.

1. **Create the tunnel**: Cloudflare dashboard → Zero Trust → Networks → Tunnels → Create a tunnel → Cloudflared. Name it (e.g. `nas`) and copy the **token** from the install command (the long string after `--token`). Skip the "install connector" step; the compose project runs it.
2. **Add a public hostname** to the tunnel: subdomain `travelvid`, domain `example.com`, service type `HTTP`, URL `travelvid:8080`. Cloudflare creates the DNS record for you.
3. **Create a folder** on the NAS, e.g. `/volume1/docker/travelvid`, with sub-folders `data` and `config`.
4. **Copy** `docker-compose.yml` and `.env.example` from this repo into it. Rename `.env.example` to `.env` and fill in:
   - `GEMINI_API_KEY`
   - `MCP_SECRET`: a long random string (at least 24 characters). It is part of the connector URL, so treat it like a password.
   - `PUBLIC_BASE_URL`: `https://travelvid.example.com`
   - `ALLOWED_HOSTS`: `travelvid.example.com`
   - `CLOUDFLARE_TUNNEL_TOKEN`: the token from step 1. Treat it like a password.
5. **Container Manager → Project → Create**, point it at the folder, use the existing `docker-compose.yml`. It starts `travelvid`, `cloudflared` and a small `watchtower` container that keeps them updated (see Updating).
6. Check: in Zero Trust the tunnel shows **Healthy**, and `https://travelvid.example.com/healthz` shows `ok` from your phone.

Cloudflare ends any single request after about 100 seconds. Short clips take well under that, but a long video can time out.

<details>
<summary>Alternative: Synology DDNS + DSM reverse proxy (no Cloudflare)</summary>

Remove the `cloudflared` service from `docker-compose.yml`, then:

1. Set `PUBLIC_BASE_URL=https://<name>.diskstation.me:<port>` and `ALLOWED_HOSTS=<name>.diskstation.me,<name>.diskstation.me:*`.
2. Control Panel → Login Portal → Advanced → Reverse Proxy → Create. Source `HTTPS`, hostname `<name>.diskstation.me`, port `<port>`; destination `HTTP`, `localhost`, `8080`. Raise the proxy timeouts to 300 seconds.
3. Control Panel → Security → Certificate → Settings: assign your Let's Encrypt certificate to the new entry.
4. Forward TCP `<port>` on your router to the NAS.
</details>

## Connect it to Claude

On claude.ai (web, once): **Settings → Connectors → Add custom connector**, URL:

```
https://travelvid.example.com/mcp/<MCP_SECRET>/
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
| `GEMINI_MODEL` | `gemini-flash-latest` | Model used for video analysis and Maps checks |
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
| `gemini_failed` | Gemini error; check the API key and model name, then retry. |
| `not_found` | Extract the video first. |
| Tunnel shows Down / Inactive | Check the `cloudflared` container log; the token in `.env` is wrong or missing. |
| HTTP 502 / Bad gateway from Cloudflare | The tunnel's public hostname must point to `http://travelvid:8080`, and the `travelvid` container must be running (check its log). |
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
