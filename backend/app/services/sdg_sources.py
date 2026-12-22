"""Clients for the external SDG data sources (UN SDG API and World Bank).

Independent of the existing World Bank service: nothing here imports or changes it.

What each client returns
  * an ObservationSeries (oldest year first) with the source's own code, unit, and retrieval time;
  * None when the source answered but has no usable numbers for this country (NEVER zero);
  * or it raises one of the exceptions below - it never returns a made-up value.

Honest limits (please read)
  * The UN SDG API response layout used here is based on its public documentation and has not been
    exercised live from this project yet. Parsing is defensive; anything unexpected raises SourceError.
    Run `python scripts/check_sdg_sources.py` to confirm against the real service.
  * UN values reported as bounds (for example "<0.1") are not converted to numbers; they are skipped
    and counted in the series warnings.
  * UN data is often split by sex/age/location. We use only the "total" rows. If a year has several
    conflicting totals we prefer the globally-harmonised one (Reporting Type "G"); if that does not
    settle it, the year is skipped and reported rather than guessed.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from datetime import datetime, timezone
from typing import NamedTuple

import requests

from app.sdg_config import sdg_settings
from app.sdg_data.types import IndicatorDef, Observation, ObservationSeries

logger = logging.getLogger(__name__)

UN_SOURCE = "UN SDG Global Database"
WB_SOURCE = "World Bank Open Data"


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
class SourceError(Exception):
    """The source answered with something we cannot use (or cannot be asked this question)."""


class SourceUnavailable(SourceError):
    """The source could not be reached (timeouts, 5xx) or is being left alone after a failure."""


class SourceRateLimited(SourceUnavailable):
    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class UnsupportedCountry(SourceError):
    """The source has no identifier for this country."""


class AmbiguousDisaggregation(SourceError):
    """Data exists but only split by sex/age/location, or with conflicting totals - no safe single value."""


# ---------------------------------------------------------------------------
# Rate-limit / failure guard
# ---------------------------------------------------------------------------
class SourceGuard:
    """After a failure, leave a source alone for a while instead of hammering it."""

    def __init__(self, name: str, clock=time.monotonic, threshold: int = 1):
        self.name, self._clock, self._until = name, clock, 0.0
        self.threshold, self._failures = threshold, 0  # consecutive failed calls needed before the source is left alone
        self._lock = threading.Lock()

    def check(self) -> None:
        with self._lock:
            remaining = self._until - self._clock()
        if remaining > 0:
            raise SourceUnavailable(f"{self.name} is being left alone after an earlier failure; retry in about {int(remaining) + 1}s")

    def trip(self, seconds: float) -> None:
        with self._lock:
            self._until = max(self._until, self._clock() + seconds)

    def record_failure(self, seconds: float) -> None:
        with self._lock:
            self._failures += 1
            if self._failures < self.threshold:
                return
            self._failures = 0
        self.trip(seconds)

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0

    def reset(self) -> None:
        with self._lock:
            self._until = 0.0
            self._failures = 0


# The World Bank hangs on random single requests (measured), so one failed call must not block every other
# indicator for the whole cooldown: it is left alone only after 3 failed calls in a row.
_guards = {UN_SOURCE: SourceGuard(UN_SOURCE), WB_SOURCE: SourceGuard(WB_SOURCE, threshold=3)}


def reset_guards() -> None:
    for guard in _guards.values():
        guard.reset()


def _retry_after_seconds(headers) -> int | None:
    try:
        value = int(float(headers.get("Retry-After")))
        return value if value > 0 else None
    except (TypeError, ValueError, AttributeError):
        return None


def _http_get_json(source: str, url: str, params: dict, *, timeout: int, retries: int):
    """GET + JSON with timeout, limited retries (timeouts / connection errors / 5xx) and a failure guard."""
    guard = _guards[source]
    guard.check()
    attempts = retries + 1
    last = "unknown error"
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(url, params=params, timeout=timeout, headers={"User-Agent": sdg_settings.user_agent})
        except (requests.Timeout, requests.ConnectionError) as error:
            last = f"{type(error).__name__}: {error}"
            logger.warning("%s request failed (attempt %s/%s): %s", source, attempt, attempts, last)
        except requests.RequestException as error:
            raise SourceError(f"{source}: {type(error).__name__}: {error}") from error
        else:
            status = response.status_code
            if status == 429:
                wait = _retry_after_seconds(response.headers) or sdg_settings.rate_limit_cooldown_seconds
                guard.trip(wait)
                raise SourceRateLimited(f"{source} rate limit reached; retry in about {wait}s", retry_after=wait)
            if status >= 500:
                last = f"HTTP {status}"
                logger.warning("%s answered %s (attempt %s/%s)", source, last, attempt, attempts)
            elif status >= 400:
                raise SourceError(f"{source} answered HTTP {status}")
            else:
                try:
                    data = response.json()
                except ValueError as error:
                    raise SourceError(f"{source} response was not valid JSON") from error
                guard.record_success()
                return data
        if attempt < attempts:
            time.sleep(0.5 * attempt)
    guard.record_failure(sdg_settings.cooldown_seconds)
    raise SourceUnavailable(f"{source} unavailable: {last}")


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------
def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_value(raw) -> float | None:
    """A finite number, or None. Bounds like '<0.1', blanks, NaN and inf are NOT numbers. A real 0 stays 0."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        number = float(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _plausible_year(year) -> bool:
    return isinstance(year, int) and sdg_settings.min_year <= year <= datetime.now(timezone.utc).year + 1


def _parse_year(raw) -> int | None:
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


_SKIPPED_TEXT = "{n} value(s) reported as bounds or non-numeric text (for example '<0.1') were not converted to numbers and are not shown."


# ---------------------------------------------------------------------------
# UN SDG API
# ---------------------------------------------------------------------------
TOTAL_CODES = frozenset({"_T", "ALLAREA", "BOTHSEX", "ALLAGE", "_Z", "ALL", "TOTAL", "NOCAT"})
TOTAL_LIKE_CODES = TOTAL_CODES | {"ALP"}  # "ALP" = "Total or no breakdown" for Type of product; a pin to it needs no warning
REPORTING_TYPE = "reporting type"  # the live API sends this as a *dimension* (G = global, N = national...)


class TotalRows(NamedTuple):
    rows_by_year: dict[int, dict]
    ambiguous_years: list[int]
    disaggregated_dropped: int
    unresolved_dimensions: dict[str, list[str]]  # dimensions with several values and no total among them
    fixed_dimensions: dict[str, str]  # dimensions with one non-total value (e.g. Age = <5Y): the series is about that group


def _dimension_values(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return [str(value)]


def _row_dimensions(row: dict) -> dict:
    dims = row.get("dimensions")
    if not isinstance(dims, dict):
        return {}
    return {str(k): v for k, v in dims.items() if str(k).strip().lower() != REPORTING_TYPE}


def _reporting_type(row: dict) -> str | None:
    dims = row.get("dimensions")
    if isinstance(dims, dict):
        for name, value in dims.items():
            if str(name).strip().lower() == REPORTING_TYPE:
                return str(value)
    attrs = row.get("attributes")
    return attrs.get("Reporting Type") if isinstance(attrs, dict) else None


def select_total_rows(rows: list[dict], pinned: dict[str, str] | None = None) -> TotalRows:
    """Keep one 'total' (all sexes / ages / locations) row per year; never guess.

    For each dimension (Sex, Age, Location ...) look at the values the series actually uses:
      * one value only  -> the series is about that group (kept, and reported as a fixed dimension);
      * several values  -> we need exactly one total code among them (BOTHSEX, ALLAREA ...) and keep only that;
      * several values and no total -> no safe single value (reported as unresolved).
    "Reporting Type" is not a disaggregation: if two rows still clash for a year we prefer 'G' (global).
    """
    seen: dict[str, set[str]] = {}
    for row in rows:
        for name, value in _row_dimensions(row).items():
            seen.setdefault(name, set()).update(_dimension_values(value))

    required: dict[str, str] = {}
    fixed: dict[str, str] = {}
    unresolved: dict[str, list[str]] = {}
    for name, values in seen.items():
        if pinned and name in pinned:  # the indicator map names the group to report (e.g. Age = 15+)
            if pinned[name] in values:
                required[name] = pinned[name]
            else:
                unresolved[name] = sorted(values)  # the requested group is not in this data: never guess
            continue
        if len(values) == 1:
            only = next(iter(values))
            if only.upper() not in TOTAL_CODES:
                fixed[name] = only
            continue
        totals = [v for v in values if v.upper() in TOTAL_CODES]
        if len(totals) == 1:
            required[name] = totals[0]
        else:
            unresolved[name] = sorted(values)
    if unresolved:
        return TotalRows({}, [], len(rows), unresolved, fixed)

    candidates: dict[int, list[dict]] = {}
    dropped = 0
    for row in rows:
        dims = _row_dimensions(row)
        if any(name in dims and wanted not in _dimension_values(dims[name]) for name, wanted in required.items()):
            dropped += 1
            continue
        year = _parse_year(row.get("timePeriodStart"))
        if year is not None:
            candidates.setdefault(year, []).append(row)
    chosen: dict[int, dict] = {}
    ambiguous: list[int] = []
    for year, options in sorted(candidates.items()):
        if len(options) > 1 and len({str(r.get("value")) for r in options}) == 1:
            options = options[:1]  # exact duplicate rows (the live API returns some series twice)
        if len(options) > 1:
            options = [r for r in options if _reporting_type(r) == "G"]
        if len(options) == 1:
            chosen[year] = options[0]
        else:
            ambiguous.append(year)
    return TotalRows(chosen, ambiguous, dropped, {}, fixed)


def iso3_to_m49(iso3) -> str | None:
    """UN area code for an ISO alpha-3 country code (ISO numeric == M49 for countries; the UN API
    uses it without leading zeros, e.g. '4' for Afghanistan). None if unknown or pycountry is missing."""
    if not isinstance(iso3, str) or len(iso3) != 3 or not iso3.isalpha():
        return None
    try:
        import pycountry
    except ImportError:
        return None
    country = pycountry.countries.get(alpha_3=iso3.upper())
    if country is None or not getattr(country, "numeric", None):
        return None
    return str(int(country.numeric))


def fetch_un_series(iso3: str, indicator: IndicatorDef, m49_resolver=None) -> ObservationSeries | None:
    if not indicator.un_series:
        raise SourceError(f"{indicator.key} has no UN SDG series mapped")
    area = (m49_resolver or iso3_to_m49)(iso3)
    if not area:
        raise UnsupportedCountry(f"No UN area code known for {iso3}")

    rows: list[dict] = []
    page, truncated = 1, False
    while True:
        payload = _http_get_json(
            UN_SOURCE, f"{sdg_settings.un_base_url}/Series/Data",
            {"seriesCode": indicator.un_series, "areaCode": area, "pageSize": sdg_settings.un_page_size, "page": page},
            timeout=sdg_settings.un_timeout, retries=sdg_settings.un_retries,
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise SourceError(f"{UN_SOURCE}: unexpected response shape")
        for r in payload["data"]:
            if not isinstance(r, dict):
                continue
            if r.get("geoAreaCode") is not None and str(r["geoAreaCode"]).lstrip("0") != str(area).lstrip("0"):
                continue
            if r.get("series") and r["series"] != indicator.un_series:
                continue
            rows.append(r)
        try:
            pages = int(payload.get("totalPages") or 1)
        except (TypeError, ValueError):
            pages = 1
        if page >= pages:
            break
        if page >= sdg_settings.un_max_pages:
            truncated = True
            break
        page += 1

    if not rows:
        return None
    totals = select_total_rows(rows, dict(indicator.un_select))
    if not totals.rows_by_year:
        if totals.unresolved_dimensions:
            detail = "; ".join(f"dimension '{name}' has values {', '.join(values)} and no total among them"
                               for name, values in sorted(totals.unresolved_dimensions.items()))
            raise AmbiguousDisaggregation(
                f"{UN_SOURCE} has data for {indicator.un_series} but no single total can be chosen: {detail}")
        raise AmbiguousDisaggregation(
            f"{UN_SOURCE} has data for {indicator.un_series} but every year has conflicting totals; no single value can be chosen safely")

    observations: list[Observation] = []
    skipped_non_numeric = 0
    latest_skipped_year = None
    for year, row in sorted(totals.rows_by_year.items()):
        value = parse_value(row.get("value"))
        if value is None:
            skipped_non_numeric += 1
            latest_skipped_year = year
            continue
        if not _plausible_year(year):
            continue
        detail = row.get("time_detail")
        note = f"Reference period {detail}" if detail not in (None, "") and str(detail) != str(year) else None
        observations.append(Observation(year=year, value=value, note=note))
    if not observations:
        return None

    warnings: list[str] = []
    if skipped_non_numeric:
        warnings.append(_SKIPPED_TEXT.format(n=skipped_non_numeric))
    if latest_skipped_year is not None and latest_skipped_year > observations[-1].year:
        warnings.append(
            f"Newer values (up to {latest_skipped_year}) are reported only as bounds or text such as '<2.5', "
            f"so the newest number shown ({observations[-1].year}) is out of date.")
    if totals.fixed_dimensions:
        scope = ", ".join(f"{name} = {value}" for name, value in sorted(totals.fixed_dimensions.items()))
        warnings.append(f"Values refer to a specific group: {scope}.")
    pinned_groups = {name: value for name, value in indicator.un_select if value.upper() not in TOTAL_LIKE_CODES}
    if pinned_groups:
        warnings.append("Values refer to a specific group: " + ", ".join(f"{n} = {v}" for n, v in sorted(pinned_groups.items())) + ".")
    if totals.ambiguous_years:
        warnings.append(f"{len(totals.ambiguous_years)} year(s) skipped because the source gave conflicting totals: {totals.ambiguous_years}.")
    if truncated:
        warnings.append("The source has more pages of data than the configured limit; older or newer years may be missing.")
    first = totals.rows_by_year[min(totals.rows_by_year)]
    attrs = first.get("attributes") if isinstance(first.get("attributes"), dict) else {}
    return ObservationSeries(
        country_iso3=iso3, indicator_key=indicator.key, source=UN_SOURCE, source_code=indicator.un_series,
        indicator_name=first.get("seriesDescription") or indicator.name, unit=indicator.unit,
        source_unit_code=attrs.get("Units"), observations=tuple(observations),
        retrieved_at=_now_iso(), source_last_updated=None, warnings=tuple(warnings),
    )


def fetch_un_goal_tree() -> list[dict]:
    """Official goals -> targets -> indicators, exactly as the UN publishes them (normalised shape)."""
    payload = _http_get_json(
        UN_SOURCE, f"{sdg_settings.un_base_url}/Goal/List", {"includechildren": "true"},
        timeout=sdg_settings.un_timeout, retries=sdg_settings.un_retries,
    )
    if not isinstance(payload, list):
        raise SourceError(f"{UN_SOURCE}: unexpected goal list shape")
    goals = []
    for raw_goal in payload:
        if not isinstance(raw_goal, dict) or not str(raw_goal.get("code", "")).isdigit():
            continue
        targets = []
        for raw_target in raw_goal.get("targets") or []:
            if not isinstance(raw_target, dict) or not raw_target.get("code"):
                continue
            indicators = [
                {"code": i.get("code"), "text": i.get("description"), "tier": i.get("tier")}
                for i in raw_target.get("indicators") or [] if isinstance(i, dict) and i.get("code")
            ]
            targets.append({"code": raw_target["code"], "text": raw_target.get("description"), "indicators": indicators})
        goals.append({
            "number": int(raw_goal["code"]), "title": raw_goal.get("title"),
            "statement": raw_goal.get("description"), "targets": targets,
        })
    return goals


# ---------------------------------------------------------------------------
# World Bank
# ---------------------------------------------------------------------------
def _split_wb(payload) -> tuple[dict, list]:
    if isinstance(payload, list) and payload and isinstance(payload[0], dict) and "message" in payload[0]:
        raise SourceError(f"{WB_SOURCE} error: {payload[0]['message']}")
    if isinstance(payload, list) and len(payload) >= 2 and isinstance(payload[0], dict):
        records = payload[1] or []  # "no data at all" arrives as [meta, null]
        if isinstance(records, list):
            return payload[0], records
    raise SourceError(f"{WB_SOURCE}: unexpected response shape")


def fetch_wb_series(iso3: str, indicator: IndicatorDef) -> ObservationSeries | None:
    if not indicator.wb_code:
        raise SourceError(f"{indicator.key} has no World Bank code mapped")
    payload = _http_get_json(
        WB_SOURCE, f"{sdg_settings.wb_base_url}/country/{iso3}/indicator/{indicator.wb_code}",
        {"format": "json", "per_page": 1000},
        timeout=sdg_settings.wb_timeout, retries=sdg_settings.wb_retries,
    )
    meta, records = _split_wb(payload)
    by_year: dict[int, float] = {}
    skipped = 0
    name = None
    for record in records:
        if not isinstance(record, dict):
            continue
        if record.get("countryiso3code") and record["countryiso3code"] != iso3:
            continue
        if (record.get("indicator") or {}).get("id") not in (None, indicator.wb_code):
            continue
        name = name or (record.get("indicator") or {}).get("value")
        raw = record.get("value")
        if raw is None:
            continue  # the World Bank's own "no value for this year"
        value, year = parse_value(raw), _parse_year(record.get("date"))
        if value is None:
            skipped += 1
            continue
        if year is None or not _plausible_year(year):
            continue
        by_year[year] = value
    if not by_year:
        return None
    warnings = []
    if skipped:
        warnings.append(_SKIPPED_TEXT.format(n=skipped))
    if indicator.wb_note:
        warnings.append(indicator.wb_note)
    return ObservationSeries(
        country_iso3=iso3, indicator_key=indicator.key, source=WB_SOURCE, source_code=indicator.wb_code,
        indicator_name=name or indicator.name, unit=indicator.unit, source_unit_code=None,
        observations=tuple(Observation(year=y, value=v) for y, v in sorted(by_year.items())),
        retrieved_at=_now_iso(), source_last_updated=(meta or {}).get("lastupdated"), warnings=tuple(warnings),
    )
