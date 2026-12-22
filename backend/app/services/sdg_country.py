"""One country's SDG page: every tracked indicator, grouped by goal, with honest statuses.

Built on services/sdg_data_service.get_series, which already handles sources, fallback, caching and
saved copies. This module only gathers the indicators in parallel (with an overall deadline, like the
country profile does) and turns each result into the JSON the frontend shows.

Rules kept here
  * Nothing is invented: a missing value is a status ("no_data", "error", "pending"), never a zero.
  * Warnings from the data layer are passed through untouched (fallback source used, saved copy shown,
    "latest value is out of date", "values refer to a specific group", ...).
  * `trend` only compares the latest value with the previous reported year, using the indicator's own
    direction. It is not a forecast, and it is null for indicators where no judgement is made.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timezone

from app.sdg_data import goals as goals_data
from app.sdg_data import indicator_map
from app.services import sdg_data_service, sdg_sources

logger = logging.getLogger(__name__)

REQUEST_DEADLINE_SECONDS = 20  # an indicator still loading after this is "pending" and finishes in the background
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="sdg-country")  # shared: bounds total concurrency


class NoSdgData(Exception):
    """Every indicator failed or is still loading, so there is nothing useful to return."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _unique(items) -> list[str]:
    seen, out = set(), []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _trend(direction: str, latest, previous) -> tuple[float | None, str | None]:
    if previous is None:
        return None, None
    change = round(latest.value - previous.value, 6)
    if direction not in ("higher_better", "lower_better"):
        return change, None
    if change == 0:
        return change, "unchanged"
    return change, "improving" if (change > 0) == (direction == "higher_better") else "worsening"


def _base_view(defn, status: str) -> dict:
    return {
        "key": defn.key, "name": defn.name, "description": defn.description, "unit": defn.unit,
        "goals": list(defn.goals), "targets": list(defn.targets), "officialCodes": list(defn.official_codes),
        "match": defn.match, "direction": defn.direction, "verified": defn.verified,
        "status": status, "value": None, "year": None, "note": None, "previous": None, "change": None,
        "trend": None, "source": None, "sourceCode": None, "indicatorName": None, "stale": False,
        "retrievedAt": None, "sourceLastUpdated": None, "definitionNote": None,
        "warnings": [], "attempts": [], "error": None,
    }


def indicator_view(defn, result, history: bool = False) -> dict:
    """One SeriesResult -> the JSON for one indicator."""
    view = _base_view(defn, result.status)
    view["attempts"] = [{"source": a.get("sourceName"), "status": a.get("status"), "stale": bool(a.get("stale"))}
                        for a in result.attempts]
    series = result.series if result.status == "available" else None
    if series is None or series.latest is None:
        if series is not None:  # a series without observations is no data, never a value
            view["status"] = "no_data"
        view["warnings"] = _unique(result.warnings)
        view["error"] = next((a.get("error") for a in result.attempts if a.get("error")), None)
        return view
    latest, previous = series.latest, series.previous
    change, trend = _trend(defn.direction, latest, previous)
    view.update({
        "unit": series.unit or defn.unit, "value": latest.value, "year": latest.year, "note": latest.note,
        "previous": {"year": previous.year, "value": previous.value} if previous else None,
        "change": change, "trend": trend,
        "source": series.source, "sourceCode": series.source_code, "indicatorName": series.indicator_name,
        "stale": bool(result.stale), "retrievedAt": series.retrieved_at, "sourceLastUpdated": series.source_last_updated,
        "definitionNote": defn.wb_note if series.source == sdg_sources.WB_SOURCE else None,
        "warnings": _unique(list(result.warnings) + list(series.warnings)),
    })
    if history:
        view["history"] = [{"year": o.year, "value": o.value, "note": o.note} for o in series.observations]
    return view


def _placeholder(defn, status: str, message: str) -> dict:
    view = _base_view(defn, status)
    view["warnings"] = [message]
    view["error"] = message if status == "error" else None
    return view


def _goal_views(indicators: list[dict], goal: int | None) -> list[dict]:
    goals = []
    for g in goals_data.GOALS:
        keys = [v["key"] for v in indicators if g.number in v["goals"]]
        if keys or goal == g.number:
            goals.append({"number": g.number, "name": g.name, "colour": g.colour, "statement": g.statement, "indicators": keys})
    return goals


def build_country_sdg(country: dict, goal: int | None = None, history: bool = False,
                      deadline: float = REQUEST_DEADLINE_SECONDS, *, allow_partial=False) -> dict:
    """The SDG page for one country dict (as returned by country_data.find_country)."""
    iso3 = country["code"]
    wanted = [d for d in indicator_map.INDICATORS if goal is None or goal in d.goals]
    futures = [(d, _pool.submit(sdg_data_service.get_series, iso3, d.key)) for d in wanted]
    end = time.monotonic() + deadline
    views = []
    for defn, future in futures:
        try:
            views.append(indicator_view(defn, future.result(timeout=max(0.0, end - time.monotonic())), history))
        except FutureTimeout:
            views.append(_placeholder(defn, "pending", "Still loading from the data sources; retry in a few seconds."))
        except Exception as error:  # get_series should never raise, but one indicator must not break the page
            logger.exception("SDG indicator %s failed for %s", defn.key, iso3)
            views.append(_placeholder(defn, "error", f"{type(error).__name__}: {error}"))
    by_status: dict[str, int] = {}
    for view in views:
        by_status[view["status"]] = by_status.get(view["status"], 0) + 1
    if not allow_partial and views and all(v["status"] in ("error", "pending") for v in views):
        raise NoSdgData("SDG data could not be loaded right now. Retry in a few seconds.")
    return {
        "country": {"id": country.get("id"), "code": iso3, "name": country.get("name")},
        "goals": _goal_views(views, goal),
        "indicators": views,
        "summary": {"total": len(views), "byStatus": by_status},
        "generatedAt": _now_iso(),
    }
