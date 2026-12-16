"""Live smoke tests: real downloads and real Gemini calls. Run with TRAVELVID_LIVE=1."""

import os

import pytest

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("TRAVELVID_LIVE") != "1", reason="live tests need TRAVELVID_LIVE=1"),
]


@pytest.fixture
def real_pipeline(tmp_path):
    from travelvid.analyzer import GeminiAnalyzer
    from travelvid.config import load_settings
    from travelvid.downloader import Downloader
    from travelvid.maps import GeminiMapsVerifier
    from travelvid.pipeline import Pipeline
    from travelvid.store import ResultStore

    env = {
        "MCP_SECRET": "live-test-secret-0123456789abcdef",
        "PUBLIC_BASE_URL": "http://localhost:8080",
        "ALLOWED_HOSTS": "localhost:*",
        **os.environ,
        "DATA_DIR": str(tmp_path / "data"),
        "CONFIG_DIR": os.environ.get("CONFIG_DIR", str(tmp_path / "config")),
    }
    settings = load_settings(env)
    return Pipeline(
        settings,
        ResultStore(settings.data_dir),
        Downloader(settings),
        GeminiAnalyzer(settings),
        GeminiMapsVerifier(settings),
    )


@pytest.mark.parametrize("env_var", ["LIVE_YOUTUBE_URL", "LIVE_TIKTOK_URL", "LIVE_FACEBOOK_URL"])
async def test_live_extract(env_var, real_pipeline):
    url = os.environ.get(env_var) or pytest.skip(f"{env_var} unset")
    result = await real_pipeline.extract(url, "en")
    assert result.places
    assert all(p.name.strip() for p in result.places)
    assert any(p.frames for p in result.places)
