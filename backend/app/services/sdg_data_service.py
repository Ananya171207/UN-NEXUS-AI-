"""SDG data service: caching, source fallback, last-good snapshots and provenance.

Rules this module enforces
  * Sources are tried in order (UN SDG Global Database first, then World Bank).
  * A series always comes from ONE source. We never merge two sources into one series; if the fallback
    source is used the result says so (see `warnings` and `attempts`).
  * "No data" and "ambiguous" answers are cached too (no repeated calls for the same question);
    errors are never cached.
  * If a refresh fails, the last good copy (memory, then disk) is returned marked `stale: True`.
  * Nothing here ever invents a value. Missing data is a status, not a zero.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading

from app.sdg_config import sdg_settings
from app.sdg_data import goals as goals_data
from app.sdg_data import indicator_map
from app.sdg_data.types import Observation, ObservationSeries, OfficialGoalResult, SeriesResult
from app.services import sdg_sources
from app.services.cache import MISSING, TTLCache

logger = logging.getLogger(__name__)

_cache = TTLCache()
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def reset_state() -> None:
    """Forget everything held in memory (used by tests; disk snapshots are left alone)."""
    _cache.clear()
    with _locks_guard:
        _locks.clear()


def snapshot_dir() -> str:
    return sdg_settings.snapshot_dir


# ---------------------------------------------------------------------------
# (De)serialisation, used for the disk snapshots
# ---------------------------------------------------------------------------
def series_to_dict(series: ObservationSeries) -> dict:
    return {
        "country_iso3": series.country_iso3, "indicator_key": series.indicator_key,
        "source": series.source, "source_code": series.source_code,
        "indicator_name": series.indicator_name, "unit": series.unit,
        "source_unit_code": series.source_unit_code,
        "observations": [{"year": o.year, "value": o.value, "note": o.note} for o in series.observations],
        "retrieved_at": series.retrieved_at, "source_last_updated": series.source_last_updated,
        "warnings": list(series.warnings),
    }


def series_from_dict(data) -> ObservationSeries | None:
    """Rebuild a series from a snapshot; None if the data is not in the expected shape."""
    try:
        if not isinstance(data, dict) or not isinstance(data["observations"], list):
            return None
        return ObservationSeries(
            country_iso3=str(data["country_iso3"]), indicator_key=str(data["indicator_key"]),
            source=str(data["source"]), source_code=str(data["source_code"]),
            indicator_name=data.get("indicator_name"), unit=str(data["unit"]),
            source_unit_code=data.get("source_unit_code"),
            observations=tuple(Observation(year=int(o["year"]), value=float(o["value"]), note=o.get("note"))
                               for o in data["observations"]),
            retrieved_at=str(data["retrieved_at"]), source_last_updated=data.get("source_last_updated"),
            warnings=tuple(str(w) for w in data.get("warnings") or ()),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _write_json(path: str, payload) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(tmp, path)  # atomic: a crash never leaves a half-written snapshot
    except OSError as error:
        logger.warning("Could not save SDG snapshot %s: %s", path, error)


def _read_json(path: str):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _series_snapshot_path(source_key: str, iso3: str, indicator_key: str) -> str:
    return os.path.join(snapshot_dir(), source_key, f"{iso3}__{indicator_key}.json")


# ---------------------------------------------------------------------------
# Series
# ---------------------------------------------------------------------------
def _normalise_iso3(code) -> str | None:
    if not isinstance(code, str):
        return None
    code = code.strip()
    return code.upper() if len(code) == 3 and code.isalpha() else None


def _stale_copy(cache_key: str, source_key: str, iso3: str, indicator_key: str) -> ObservationSeries | None:
    held = _cache.get_stale(cache_key)
    if held is not MISSING and held[0] == "series":
        return held[1]
    return series_from_dict(_read_json(_series_snapshot_path(source_key, iso3, indicator_key)))


def _load_from_source(source_key: str, source_name: str, fetch, iso3: str, indicator, force_refresh: bool):
    """-> (status, series|None, stale, error|None). Never raises."""
    cache_key = f"{source_key}:{iso3}:{indicator.key}"
    if not force_refresh:
        cached = _cache.get(cache_key, sdg_settings.cache_seconds)
        if cached is not MISSING:
            return cached[0] if cached[0] != "series" else "available", cached[1], False, cached[2] if len(cached) > 2 else None
    with _lock_for(cache_key):
        if not force_refresh:
            cached = _cache.get(cache_key, sdg_settings.cache_seconds)
            if cached is not MISSING:
                return cached[0] if cached[0] != "series" else "available", cached[1], False, cached[2] if len(cached) > 2 else None
        try:
            series = fetch(iso3, indicator)
        except sdg_sources.AmbiguousDisaggregation as error:
            _cache.set(cache_key, ("ambiguous_disaggregation", None, str(error)))
            return "ambiguous_disaggregation", None, False, str(error)
        except sdg_sources.UnsupportedCountry as error:
            _cache.set(cache_key, ("unsupported_country", None, str(error)))
            return "unsupported_country", None, False, str(error)
        except sdg_sources.SourceError as error:
            stale = _stale_copy(cache_key, source_key, iso3, indicator.key)
            if stale is not None:
                return "available", stale, True, str(error)
            return "error", None, False, str(error)
        except Exception as error:  # a source problem must never crash a request
            logger.exception("Unexpected failure fetching %s for %s from %s", indicator.key, iso3, source_name)
            stale = _stale_copy(cache_key, source_key, iso3, indicator.key)
            if stale is not None:
                return "available", stale, True, f"{type(error).__name__}: {error}"
            return "error", None, False, f"{type(error).__name__}: {error}"
        if series is None:
            _cache.set(cache_key, ("no_data", None))
            return "no_data", None, False, None
        _cache.set(cache_key, ("series", series))
        _write_json(_series_snapshot_path(source_key, iso3, indicator.key), series_to_dict(series))
        return "available", series, False, None


_FALLBACK_REASON = {
    "no_data": "had no data for this country",
    "ambiguous_disaggregation": "only had data split by sex, age or location (no clear total)",
    "unsupported_country": "does not cover this country",
    "error": "could not be reached",
}


def get_series(country_iso3, indicator_key, *, force_refresh: bool = False) -> SeriesResult:
    """Latest + historical observations of one indicator for one country (ISO alpha-3)."""
    indicator = indicator_map.get_indicator(indicator_key)
    if indicator is None:
        return SeriesResult(status="unsupported_indicator", country_iso3=None, indicator_key=None,
                            warnings=[f"Unknown indicator {indicator_key!r}."])
    iso3 = _normalise_iso3(country_iso3)
    if iso3 is None:
        return SeriesResult(status="unsupported_country", country_iso3=None, indicator_key=indicator.key,
                            warnings=["Country must be an ISO alpha-3 code such as 'IND'."])

    sources = []
    if indicator.un_series:
        sources.append(("un", sdg_sources.UN_SOURCE, sdg_sources.fetch_un_series))
    if indicator.wb_code:
        sources.append(("wb", sdg_sources.WB_SOURCE, sdg_sources.fetch_wb_series))

    result = SeriesResult(status="no_data", country_iso3=iso3, indicator_key=indicator.key)
    skipped: list[tuple[str, str]] = []  # (source name, status) of sources tried before the one used
    for source_key, source_name, fetch in sources:
        status, series, stale, error = _load_from_source(source_key, source_name, fetch, iso3, indicator, force_refresh)
        result.attempts.append({"source": source_key, "sourceName": source_name,
                                "status": "available" if series is not None else status,
                                "error": error, "stale": stale})
        if series is not None:
            result.status, result.series, result.stale = "available", series, stale
            for name, why in skipped:
                result.warnings.append(f"{name} {_FALLBACK_REASON.get(why, 'was not usable')}; {source_name} series used instead. Definitions may differ.")
            if stale:
                result.warnings.append(
                    f"Could not refresh from {source_name}; showing the last saved copy from {series.retrieved_at}, "
                    "which may be older than the source's current data.")
            return result
        skipped.append((source_name, status))
    if any(a["status"] == "error" for a in result.attempts):
        result.status = "error"
        result.warnings.append("No source could be reached for this indicator right now; no value is shown.")
    return result


# ---------------------------------------------------------------------------
# Official goal / target text (from the UN, never typed by us)
# ---------------------------------------------------------------------------
_TREE_KEY = "goal_tree"


def _tree_snapshot_path() -> str:
    return os.path.join(snapshot_dir(), "goal_tree.json")


def _load_tree(force_refresh: bool):
    """-> (tree|None, stale, error|None)"""
    if not force_refresh:
        cached = _cache.get(_TREE_KEY, sdg_settings.goal_tree_cache_seconds)
        if cached is not MISSING:
            return cached, False, None
    with _lock_for(_TREE_KEY):
        if not force_refresh:
            cached = _cache.get(_TREE_KEY, sdg_settings.goal_tree_cache_seconds)
            if cached is not MISSING:
                return cached, False, None
        try:
            tree = sdg_sources.fetch_un_goal_tree()
        except Exception as error:  # SourceError or anything unexpected
            if not isinstance(error, sdg_sources.SourceError):
                logger.exception("Unexpected failure loading the UN goal tree")
            stale = _cache.get_stale(_TREE_KEY)
            if stale is MISSING:
                snap = _read_json(_tree_snapshot_path())
                stale = snap if isinstance(snap, list) else None
            return (stale if stale is not None else None), stale is not None, str(error)
        _cache.set(_TREE_KEY, tree)
        _write_json(_tree_snapshot_path(), tree)
        return tree, False, None


def get_official_goal(number, *, force_refresh: bool = False) -> OfficialGoalResult:
    """Official goal statement, targets and indicators as published by the UN."""
    if goals_data.get_goal(number) is None:
        return OfficialGoalResult(status="not_found", warnings=["Goal number must be an integer from 1 to 17."])
    tree, stale, error = _load_tree(force_refresh)
    if tree is None:
        return OfficialGoalResult(
            status="unavailable",
            warnings=[f"Official target text could not be loaded from the UN SDG API ({error}). No targets are shown rather than guessing."])
    goal = next((g for g in tree if g.get("number") == number), None)
    if goal is None:
        return OfficialGoalResult(status="not_found", stale=stale, warnings=["The UN goal list did not include this goal."])
    warnings = [f"Could not refresh official target text ({error}); showing the last saved copy."] if stale else []
    return OfficialGoalResult(status="available", goal=goal, stale=stale, warnings=warnings)
