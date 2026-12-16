#!/bin/sh
set -e

case "${YTDLP_AUTO_UPDATE:-nightly}" in
  off) echo "[entrypoint] yt-dlp auto-update disabled" ;;
  stable) pip install --no-cache-dir -q -U "yt-dlp[default]" \
            && echo "[entrypoint] yt-dlp updated (stable): $(yt-dlp --version)" \
            || echo "[entrypoint] WARNING: yt-dlp update failed; using bundled version" ;;
  *) pip install --no-cache-dir -q -U --pre "yt-dlp[default]" \
       && echo "[entrypoint] yt-dlp updated (nightly): $(yt-dlp --version)" \
       || echo "[entrypoint] WARNING: yt-dlp update failed; using bundled version" ;;
esac

exec python -m travelvid
