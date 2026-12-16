"""CLI entrypoint for running the travelvid MCP server."""

from __future__ import annotations

import uvicorn

from travelvid.analyzer import GeminiAnalyzer
from travelvid.config import load_settings
from travelvid.downloader import Downloader
from travelvid.maps import GeminiMapsVerifier
from travelvid.pipeline import Pipeline
from travelvid.server import build_app
from travelvid.store import ResultStore


def main() -> None:
    """Wire application dependencies from environment settings and run uvicorn."""
    settings = load_settings()
    store = ResultStore(settings.data_dir)
    downloader = Downloader(settings)
    analyzer = GeminiAnalyzer(settings)
    maps = GeminiMapsVerifier(settings)
    pipeline = Pipeline(settings, store, downloader, analyzer, maps)
    app = build_app(settings, pipeline, store)
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=settings.port,
        proxy_headers=True,
        forwarded_allow_ips="*",
        timeout_keep_alive=75,
    )


if __name__ == "__main__":
    main()
