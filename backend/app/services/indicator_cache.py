"""Warm the existing World Bank caches with the last downloaded observations."""
import json
import logging
from pathlib import Path

from app.services import worldbank as wb

PATH = Path(__file__).resolve().parents[1] / "data/worldbank.json"
log = logging.getLogger(__name__)


def prepare(use_snapshot=True):
    if not use_snapshot or not PATH.exists():
        return {}
    try:
        series = json.loads(PATH.read_text(encoding="utf-8"))
        if not isinstance(series, dict):
            raise ValueError("invalid indicator cache")
        for indicator in wb.INDICATORS:
            key = indicator.key
            batch = series.get(key)
            if not batch or batch.get("code") != indicator.code:
                continue
            rows = {}
            for iso3, (year, value) in batch["latest"].items():
                rows[iso3] = {"value": value, "year": year}
                record = wb._result(indicator, "available", value=value, year=year,
                                    name=batch["name"], source_updated=batch.get("updated"))
                record["fetchedAt"] = batch["fetched"]
                wb._cache.set(f"{iso3}:{key}", record)
            wb._cache.set(f"bulk:{key}", rows)
        # Cache missing observations too. An empty cell is different from zero.
        all_codes = set().union(*(b["latest"] for b in series.values()))
        for key, batch in series.items():
            if key not in wb.BY_KEY or batch["code"] != wb.BY_KEY[key].code:
                continue
            for code in all_codes.difference(batch["latest"]):
                record = wb._result(wb.BY_KEY[key], "no_data", name=batch["name"], source_updated=batch.get("updated"))
                record["fetchedAt"] = batch["fetched"]
                wb._cache.set(f"{code}:{key}", record)
        return series
    except (ValueError, OSError, TypeError, KeyError, AttributeError):
        wb.reset_cache()
        log.warning("Cannot read the indicator cache. Using World Bank requests.")
        return {}
