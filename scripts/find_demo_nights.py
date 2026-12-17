"""Find good DEMO_DATE candidates from real past weather.

For each night_date in the range and each seed farm:
  - Historical Forecast API (what a forecast said)  -> crop stage, sensitivity, rule score (offset 0)
  - Historical Weather API, ERA5 (what happened)    -> minimum temperature_2m, as an independent check
Both use the night window 18:00 on night_date to 08:00 next day, Asia/Kolkata.

Usage (from the repo root):
    python scripts/find_demo_nights.py                       # table + candidates
    python scripts/find_demo_nights.py --pick 2025-12-28     # also write shared/seed/demo.json
    python scripts/find_demo_nights.py --start 2025-12-01 --end 2026-02-28

Responses are cached in .cache/ (one file per farm and API), so reruns are fast.
"""
import argparse
import hashlib
import json
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from paalaguard.crops import crop_stage, sensitivity  # noqa: E402
from paalaguard.rules import rule_risk_score  # noqa: E402
from paalaguard.weather import (  # noqa: E402
    HISTORICAL_FORECAST_URL, RETRIES, TIMEOUT_S, TIMEZONE, VARIABLES, slice_night,
)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FARMS_FILE = ROOT / "shared" / "seed" / "farms.json"
DEMO_FILE = ROOT / "shared" / "seed" / "demo.json"
CACHE_DIR = ROOT / ".cache"


def cached_get(url: str, params: dict) -> dict | None:
    """GET with a file cache, 2 retries and the same timeout as weather.py."""
    CACHE_DIR.mkdir(exist_ok=True)
    key = hashlib.sha256((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()[:16]
    path = CACHE_DIR / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text())
    for attempt in range(RETRIES + 1):
        try:
            resp = requests.get(url, params=params, timeout=TIMEOUT_S)
            resp.raise_for_status()
            data = resp.json()
            path.write_text(json.dumps(data))
            return data
        except (requests.RequestException, ValueError) as exc:
            print(f"  ! {url} attempt {attempt + 1} failed: {exc}", file=sys.stderr)
            if attempt < RETRIES:
                time.sleep(1 + attempt)
    return None


def fetch_range(url: str, farm: dict, start: date, end: date, variables: list[str], extra=None) -> dict:
    """One request for the whole range (end + 1 day so the last night is complete)."""
    params = {
        "latitude": farm["lat"],
        "longitude": farm["lon"],
        "hourly": ",".join(variables),
        "timezone": TIMEZONE,
        "start_date": start.isoformat(),
        "end_date": (end + timedelta(days=1)).isoformat(),
        **(extra or {}),
    }
    data = cached_get(url, params)
    return (data or {}).get("hourly", {})


def era5_min(hourly: dict, night: date) -> float | None:
    """Min temperature_2m from 18:00 on night to 08:00 next day (ERA5 hourly data)."""
    start = datetime.combine(night, datetime.min.time()).replace(hour=18)
    end = start + timedelta(hours=14)
    values = [
        t for ts, t in zip(hourly.get("time", []), hourly.get("temperature_2m", []))
        if t is not None and start <= datetime.fromisoformat(ts) <= end
    ]
    return min(values) if values else None


def nights(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def analyse(farms: list[dict], start: date, end: date) -> list[dict]:
    rows = []
    hf = {}
    era = {}
    for f in farms:
        print(f"Fetching {f['farm_id']} ...", file=sys.stderr)
        hf[f["farm_id"]] = fetch_range(HISTORICAL_FORECAST_URL, f, start, end, VARIABLES)
        era[f["farm_id"]] = fetch_range(ARCHIVE_URL, f, start, end, ["temperature_2m"], {"models": "era5"})

    for night in nights(start, end):
        row = {"night_date": night.isoformat(), "farms": {}}
        for f in farms:
            fid = f["farm_id"]
            stage = crop_stage(f["crop"], f["sowing_date"], night)
            sens = sensitivity(f["crop"], stage)
            window = slice_night(hf[fid], night) if hf[fid] else None
            r = rule_risk_score(window, sens, 0) if window else None
            row["farms"][fid] = {
                "stage": stage,
                "sensitivity": sens,
                "risk": r["risk"] if r else None,
                "score": r["score"] if r else None,
                "rule_points": r["rule_points"] if r else None,
                "rule_reasons": r["rule_reasons"] if r else [],
                "era5_min_c": era5_min(era[fid], night) if era[fid] else None,
            }
        rows.append(row)
    return rows


def is_candidate(row: dict) -> bool:
    f = row["farms"]
    return (f["F-AGR-001"]["risk"] == "WARN" and f["F-HIS-002"]["risk"] == "WARN"
            and f["F-BAT-003"]["risk"] == "NONE")


def fmt_temp(x):
    return f"{x:5.1f}" if x is not None else "  n/a"


def print_table(rows, farm_ids):
    short = [fid.split("-")[1] for fid in farm_ids]
    head = "night_date  | " + " ".join(f"{s:>11}" for s in short) + " | ERA5 min C: " + " ".join(f"{s:>5}" for s in short)
    print(head)
    print("-" * len(head))
    for row in rows:
        risks = " ".join(
            f"{(row['farms'][fid]['risk'] or 'n/a'):>5}({row['farms'][fid]['score'] if row['farms'][fid]['score'] is not None else '-':>4})"
            for fid in farm_ids
        )
        temps = " ".join(fmt_temp(row["farms"][fid]["era5_min_c"]) for fid in farm_ids)
        mark = "  <- candidate" if is_candidate(row) else ""
        print(f"{row['night_date']}  | {risks} |             {temps}{mark}")


def why_text(row: dict) -> str:
    f = row["farms"]
    a, h, b = f["F-AGR-001"], f["F-HIS-002"], f["F-BAT-003"]
    return (
        f"Historical Forecast: F-AGR-001 WARN score {a['score']} ({', '.join(a['rule_reasons'])}); "
        f"F-HIS-002 WARN score {h['score']} ({', '.join(h['rule_reasons'])}); "
        f"F-BAT-003 NONE score {b['score']} (wheat, sensitivity {b['sensitivity']}). "
        f"ERA5 min temperature_2m: Agra {a['era5_min_c']} C, Hisar {h['era5_min_c']} C, Bathinda {b['era5_min_c']} C."
    )


def main() -> int:
    p = argparse.ArgumentParser(description="Find Paala Guard demo nights from past weather")
    p.add_argument("--start", default="2025-12-01")
    p.add_argument("--end", default="2026-02-28")
    p.add_argument("--pick", help="YYYY-MM-DD: write shared/seed/demo.json for this night")
    p.add_argument("--force", action="store_true", help="allow --pick for a night that is not a candidate")
    a = p.parse_args()

    farms = json.loads(FARMS_FILE.read_text())
    farm_ids = [f["farm_id"] for f in farms]
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)

    rows = analyse(farms, start, end)
    print_table(rows, farm_ids)

    cands = [r for r in rows if is_candidate(r) and r["farms"]["F-AGR-001"]["era5_min_c"] is not None]
    cands.sort(key=lambda r: r["farms"]["F-AGR-001"]["era5_min_c"])
    print("\nBest demo candidates (AGR WARN, HIS WARN, BAT NONE), coldest ERA5 at Agra first:")
    if not cands:
        print("  none found in this range")
    for r in cands:
        f = r["farms"]
        print(f"  {r['night_date']}  Agra ERA5 min {f['F-AGR-001']['era5_min_c']} C  "
              f"AGR {f['F-AGR-001']['score']}  HIS {f['F-HIS-002']['score']}  BAT {f['F-BAT-003']['score']}")

    if a.pick:
        row = next((r for r in rows if r["night_date"] == a.pick), None)
        if row is None:
            print(f"\n{a.pick} is outside --start/--end.", file=sys.stderr)
            return 1
        if not is_candidate(row) and not a.force:
            print(f"\n{a.pick} is not a candidate. Use --force to write it anyway.", file=sys.stderr)
            return 1
        why = why_text(row) if is_candidate(row) else "Picked with --force (not a candidate)."
        DEMO_FILE.write_text(json.dumps({"demo_date": a.pick, "why": why}, indent=2, ensure_ascii=False) + "\n")
        print(f"\nWrote {DEMO_FILE.relative_to(ROOT)}: {a.pick}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
