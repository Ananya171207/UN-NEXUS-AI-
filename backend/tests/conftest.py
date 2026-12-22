"""Keeps every test off the network: event location extraction uses a fixed country list."""
import os
import pytest

# Ignore local credentials and settings, even after the launcher has written .env.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
for key in ("AI_PROVIDER", "GROQ_API_KEY", "GROQ_MODEL", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL",
            "SEARCH_PROVIDER", "SEARCH_API_KEY", "DASHBOARD_GROQ_API_KEY", "LLM_API_KEY",
            "REST_COUNTRIES_API_KEY", "LLM_PROVIDER", "ADMIN_TOKEN", "USE_INDICATOR_SNAPSHOT"):
    os.environ.pop(key, None)

from research.config import Settings as ResearchSettings
ResearchSettings.model_config["env_file"] = None

from app.services import ai_common, locations
from tests.fixtures_countries import provider


@pytest.fixture(autouse=True)
def _fixed_country_list_for_locations():
    locations.set_country_provider(provider)
    yield
    locations.set_country_provider(None)


@pytest.fixture(autouse=True)
def _ai_cache_in_memory_only():
    """Tests must never create or read the real AI cache file."""
    ai_common.set_cache(ai_common.AICache(":memory:"))
    yield
    ai_common.set_cache(ai_common.AICache(":memory:"))


@pytest.fixture(autouse=True)
def _isolated_news_snapshot(monkeypatch, tmp_path):
    from app.services import event_sources
    monkeypatch.setattr(event_sources, "HISTORY", tmp_path / "last_news.sqlite3")
