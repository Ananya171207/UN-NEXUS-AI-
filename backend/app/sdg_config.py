"""Settings for the SDG Progress Tracker module.

Kept separate from app/config.py on purpose, so the existing configuration is untouched.
Every value can be overridden with an environment variable (or the backend .env file).
Nothing secret lives here.
"""
import logging
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()  # harmless if app/config.py already did it

logger = logging.getLogger(__name__)


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Ignoring invalid integer for %s: %r", name, raw)
        return default


@dataclass(frozen=True)
class SdgSettings:
    user_agent: str

    # UN Statistics Division SDG API
    un_base_url: str
    un_timeout: int
    un_retries: int  # extra attempts after a timeout / connection error / 5xx
    un_page_size: int
    un_max_pages: int

    # World Bank Open Data (used by the SDG module independently of the existing service)
    wb_base_url: str
    wb_timeout: int
    wb_retries: int

    # After a failure a source is left alone for this long (seconds)
    cooldown_seconds: int
    rate_limit_cooldown_seconds: int  # used when a source answers 429 without Retry-After

    # SDG data is annual, so a long cache is appropriate
    cache_seconds: int
    goal_tree_cache_seconds: int

    # Last-good copies on disk, used only when a source is down
    snapshot_dir: str

    # Observation years outside [min_year, current year + 1] are treated as invalid
    min_year: int


def load_sdg_settings() -> SdgSettings:
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return SdgSettings(
        user_agent=os.getenv("USER_AGENT", "UN-NEXUS-AI/1.0"),
        un_base_url=os.getenv("SDG_UN_BASE_URL", "https://unstats.un.org/SDGAPI/v1/sdg"),
        un_timeout=_get_int("SDG_UN_TIMEOUT", 6),
        un_retries=_get_int("SDG_UN_RETRIES", 1),
        un_page_size=_get_int("SDG_UN_PAGE_SIZE", 1000),
        un_max_pages=_get_int("SDG_UN_MAX_PAGES", 20),
        wb_base_url=os.getenv("SDG_WB_BASE_URL", "https://api.worldbank.org/v2"),
        wb_timeout=_get_int("SDG_WB_TIMEOUT", 6),
        wb_retries=_get_int("SDG_WB_RETRIES", 1),
        cooldown_seconds=_get_int("SDG_SOURCE_COOLDOWN_SECONDS", 120),
        rate_limit_cooldown_seconds=_get_int("SDG_RATE_LIMIT_COOLDOWN_SECONDS", 300),
        cache_seconds=_get_int("SDG_CACHE_SECONDS", 86400),
        goal_tree_cache_seconds=_get_int("SDG_GOAL_TREE_CACHE_SECONDS", 604800),
        snapshot_dir=os.getenv("SDG_SNAPSHOT_DIR", os.path.join(backend_dir, ".sdg_cache")),
        min_year=_get_int("SDG_MIN_YEAR", 1900),
    )


sdg_settings = load_sdg_settings()
