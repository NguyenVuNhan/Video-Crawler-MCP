FROM python:3.12-slim

ARG APP_UID=1026
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data \
    CONFIG_DIR=/config \
    PATH=/opt/venv/bin:$PATH

LABEL org.opencontainers.image.source="https://github.com/NguyenVuNhan/Video-Crawler-MCP" \
      org.opencontainers.image.description="Remote MCP server that extracts places, tips and screenshots from travel videos"

# yt-dlp needs a JavaScript runtime to see all YouTube formats
COPY --from=denoland/deno:bin-2.9.9 /deno /usr/local/bin/deno

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg curl \
 && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .

COPY docker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh \
 && useradd --uid "${APP_UID}" --create-home app \
 && mkdir -p /data /config \
 && chown -R app /data /config /opt/venv

USER app
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s \
  CMD curl -fsS "http://127.0.0.1:${PORT:-8080}/healthz" || exit 1
ENTRYPOINT ["/entrypoint.sh"]
