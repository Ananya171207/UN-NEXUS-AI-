"""Build a compact, dated cache from World Bank Open Data, excluding invented values."""
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import requests

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.services.worldbank import INDICATORS, BASE_URL  # noqa: E402

FILE = BACKEND / "app/data/worldbank.json"


def load(indicator):
    url = f"{BASE_URL}/country/all/indicator/{indicator.code}?format=json&per_page=20000"
    for attempt in range(2):
        if attempt:
            url = f"{BASE_URL}/country/all/indicator/{indicator.code}?format=json&mrnev=1&per_page=400"
        try:
            r = requests.get(url, timeout=25)
            r.raise_for_status()
            meta, rows = r.json()
            if int(meta.get("pages",0)) != 1 or len(rows) != int(meta["total"]):
                raise ValueError("incomplete series")
            countries, trend = {}, {}
            for row in rows:
                code, year, value = row.get("countryiso3code"), row.get("date"), row.get("value")
                if (not code or len(code)!=3 or not year or not year.isdigit() or
                        not isinstance(value,(float,int)) or not math.isfinite(value)):
                    continue
                if row["indicator"]["id"] != indicator.code:
                    raise ValueError("indicator mismatch")
                if code not in countries or year > countries[code][0]:
                    countries[code] = [year,value]
                if code == "WLD":
                    trend[year] = value
            if not countries:
                raise ValueError("no observations")
            print(indicator.code, len(countries), "areas", meta.get("lastupdated"), flush=True)
            return {"url":url,"code":indicator.code,"name":rows[0]["indicator"]["value"],
                    "updated":meta.get("lastupdated"),"fetched":datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "latest":countries,"world":dict(sorted(trend.items())[-12:])}
        except (requests.RequestException,KeyError,ValueError,TypeError) as exc:
            print(indicator.code, type(exc).__name__, flush=True)
            if not attempt:
                time.sleep(2)
    return None


def main():
    old = json.loads(FILE.read_text(encoding="utf-8")) if FILE.is_file() else {}
    changed = 0
    selected = [i for i in INDICATORS if "--missing" not in sys.argv or i.key not in old]
    with ThreadPoolExecutor(max_workers=3) as workers:
        for indicator, result in zip(selected,workers.map(load, selected)):
            if result:
                if len(result["world"]) < 2:
                    result["world"] = dict(sorted({**old.get(indicator.key, {}).get("world", {}), **result["world"]}.items())[-12:])
                old[indicator.key] = result
                changed += 1
                tmp = FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(old, separators=(",",":"),ensure_ascii=False),encoding="utf-8")
                tmp.replace(FILE)
    print(f"Updated {changed}/{len(INDICATORS)} series. Kept older copies for unavailable series.")
    return 0 if changed or not selected else 1


if __name__ == "__main__":
    raise SystemExit(main())
