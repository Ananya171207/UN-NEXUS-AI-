"""Check which SDG indicators really return data, per source and country (run this on YOUR machine).

Usage (from the backend folder, with the venv active):
    python scripts/check_sdg_sources.py                      # 10 sample countries (about 3-5 minutes)
    python scripts/check_sdg_sources.py --quick              # 3 countries, much faster
    python scripts/check_sdg_sources.py --countries IND,BRA  # your own list (ISO alpha-3)

It talks to the REAL UN SDG API and World Bank, bypasses all caches, and writes:
    sdg_coverage_report.json   (full detail)
    sdg_coverage_report.md     (readable summary)
Please share the printed summary (or the .md file) so the mappings can be corrected from facts.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.sdg_config import sdg_settings  # noqa: E402
from app.sdg_data import goals as goals_data  # noqa: E402
from app.sdg_data import indicator_map  # noqa: E402
from app.services import sdg_sources as src  # noqa: E402

DEFAULT_COUNTRIES = ["IND", "BRA", "NGA", "DEU", "USA", "CHN", "ETH", "BGD", "JPN", "ZAF"]
QUICK_COUNTRIES = ["IND", "NGA", "DEU"]
PAUSE_SECONDS = 0.3  # be polite to the public APIs
UNREACHABLE_LIMIT = 5  # give up on a source after this many failed calls in a row


def check_one(source: str, fetch, iso3: str, indicator) -> dict:
    """Run one fetch and describe the outcome. Never raises."""
    try:
        series = fetch(iso3, indicator)
    except src.AmbiguousDisaggregation as error:
        return {"status": "ambiguous_disaggregation", "detail": str(error)}
    except src.UnsupportedCountry as error:
        return {"status": "unsupported_country", "detail": str(error)}
    except src.SourceRateLimited as error:
        return {"status": "rate_limited", "detail": str(error)}
    except src.SourceUnavailable as error:
        return {"status": "unreachable", "detail": str(error)}
    except src.SourceError as error:
        return {"status": "error", "detail": str(error)}
    except Exception as error:  # report, never crash the whole run
        return {"status": "error", "detail": f"{type(error).__name__}: {error}"}
    if series is None:
        return {"status": "no_data"}
    latest = series.latest
    return {
        "status": "ok", "observations": len(series.observations),
        "firstYear": series.observations[0].year, "latestYear": latest.year, "latestValue": latest.value,
        "sourceName": series.indicator_name, "sourceUnitCode": series.source_unit_code,
        "warnings": list(series.warnings),
    }


def check_geo_mapping(countries: list[str]) -> list[dict]:
    """Does our ISO3 -> UN area code mapping agree with the UN's own area list?"""
    rows = []
    try:
        areas = src._http_get_json(src.UN_SOURCE, f"{sdg_settings.un_base_url}/GeoArea/List", {},
                                   timeout=sdg_settings.un_timeout, retries=sdg_settings.un_retries)
        by_code = {str(a.get("geoAreaCode")): a.get("geoAreaName") for a in areas if isinstance(a, dict)}
    except src.SourceError as error:
        return [{"country": c, "status": "could_not_load_un_area_list", "detail": str(error)} for c in countries]
    for iso3 in countries:
        code = src.iso3_to_m49(iso3)
        rows.append({"country": iso3, "m49": code, "unName": by_code.get(code),
                     "status": "ok" if code and code in by_code else "mismatch"})
    return rows


def check_goal_tree() -> dict:
    try:
        tree = src.fetch_un_goal_tree()
    except src.SourceError as error:
        return {"status": "error", "detail": str(error)}
    per_goal = {g["number"]: {"title": g["title"], "targets": len(g["targets"]),
                              "indicators": sum(len(t["indicators"]) for t in g["targets"])} for g in tree}
    return {"status": "ok", "goalsFound": len(tree), "perGoal": per_goal,
            "totalTargets": sum(v["targets"] for v in per_goal.values()),
            "missingGoals": [n for n in range(1, 18) if n not in per_goal]}


def run(countries: list[str], pause: float = PAUSE_SECONDS, out_prefix: str = "sdg_coverage_report", log=print) -> dict:
    report = {"generatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "countries": countries}
    log("Checking the UN goal list ...")
    report["goalTree"] = check_goal_tree()
    log("Checking country-code mapping ...")
    report["geoMapping"] = check_geo_mapping(countries)

    dead: set[str] = set()  # sources that really stopped answering; skip them instead of waiting
    streak = {"un": 0, "wb": 0}  # consecutive "could not reach" results per source
    results: dict[str, dict] = {}
    for indicator in indicator_map.INDICATORS:
        per_source: dict[str, dict] = {}
        for label, fetch, has_code in (
            ("un", src.fetch_un_series, indicator.un_series), ("wb", src.fetch_wb_series, indicator.wb_code),
        ):
            if not has_code:
                continue
            per_source[label] = {}
            for iso3 in countries:
                if label in dead:
                    per_source[label][iso3] = {"status": "skipped", "detail": "source stopped answering earlier in this run"}
                    continue
                src.reset_guards()  # every probe is independent: one bad call must not block the next ones
                outcome = check_one(label, fetch, iso3, indicator)
                per_source[label][iso3] = outcome
                if outcome["status"] == "unreachable":
                    streak[label] += 1
                else:
                    streak[label] = 0
                if outcome["status"] == "rate_limited" or streak[label] >= UNREACHABLE_LIMIT:
                    dead.add(label)
                    log(f"  ! {label.upper()} stopped answering ({outcome['detail']}); skipping it for the rest of the run")
                time.sleep(pause)
        results[indicator.key] = per_source
        summary = ", ".join(
            f"{label.upper()} {sum(1 for o in per.values() if o['status'] == 'ok')}/{len(per)}" for label, per in per_source.items())
        log(f"  {indicator.key:38s} {summary}")
    report["indicators"] = results

    with open(f"{out_prefix}.json", "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
    with open(f"{out_prefix}.md", "w", encoding="utf-8") as handle:
        handle.write(render_markdown(report))
    log(f"\nWrote {out_prefix}.json and {out_prefix}.md")
    return report


def render_markdown(report: dict) -> str:
    countries = report["countries"]
    lines = [f"# SDG source coverage check ({report['generatedAt']})", "", f"Countries checked: {', '.join(countries)}", ""]
    tree = report["goalTree"]
    if tree["status"] == "ok":
        lines += [f"UN goal list: {tree['goalsFound']} goals, {tree['totalTargets']} targets loaded. Missing goals: {tree['missingGoals'] or 'none'}.", ""]
    else:
        lines += [f"UN goal list: FAILED - {tree.get('detail')}", ""]
    bad = [r for r in report["geoMapping"] if r["status"] != "ok"]
    lines += [f"Country-code mapping problems: {bad or 'none'}", ""]
    lines += ["| Indicator | Source | Code | Countries with data | Statuses seen | Latest years | Verdict |", "|---|---|---|---|---|---|---|"]
    for ind in indicator_map.INDICATORS:
        for label, code in (("un", ind.un_series), ("wb", ind.wb_code)):
            if not code:
                continue
            per = report["indicators"][ind.key][label]
            ok = [o for o in per.values() if o["status"] == "ok"]
            statuses = sorted({o["status"] for o in per.values()})
            years = sorted({o["latestYear"] for o in ok})
            if ok:
                verdict = "works"
            elif statuses and set(statuses) <= {"error"}:
                verdict = "CHECK CODE (every call errored)"
            elif set(statuses) <= {"no_data"}:
                verdict = "no data for these countries (code may still be right)"
            else:
                verdict = "see statuses"
            lines.append(f"| {ind.key} | {label.upper()} | `{code}` | {len(ok)}/{len(per)} | {', '.join(statuses)} | {years[0] if years else '-'}-{years[-1] if years else '-'} | {verdict} |")
    details: list[str] = []
    for ind in indicator_map.INDICATORS:
        for label in ("un", "wb"):
            seen: set[tuple[str, str]] = set()
            for outcome in report["indicators"][ind.key].get(label, {}).values():
                if outcome["status"] in ("ok", "skipped"):
                    continue
                item = (outcome["status"], str(outcome.get("detail") or "")[:300])
                if item not in seen:
                    seen.add(item)
                    details.append(f"- {ind.key} ({label.upper()}): {item[0]}" + (f" - {item[1]}" if item[1] else ""))
    if details:
        lines += ["", "## Why some series did not work", ""] + details
    notes = sorted({w for ind in indicator_map.INDICATORS for per in report["indicators"][ind.key].values()
                    for o in per.values() if o["status"] == "ok" for w in o.get("warnings", [])})
    if notes:
        lines += ["", "## Notes the data itself carried", ""] + [f"- {n}" for n in notes]
    lines += ["", "Nothing is marked `verified` in the code until you and I have reviewed this table together."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--countries", help="Comma-separated ISO alpha-3 codes (default: 10 sample countries)")
    parser.add_argument("--quick", action="store_true", help="Check only 3 countries")
    parser.add_argument("--out", default="sdg_coverage_report", help="Output file prefix (default: sdg_coverage_report)")
    args = parser.parse_args(argv)
    if args.countries:
        countries = [c.strip().upper() for c in args.countries.split(",") if c.strip()]
    else:
        countries = QUICK_COUNTRIES if args.quick else DEFAULT_COUNTRIES
    bad = [c for c in countries if len(c) != 3 or not c.isalpha()]
    if bad:
        print(f"Not ISO alpha-3 codes: {bad}")
        return 2
    run(countries, out_prefix=args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
