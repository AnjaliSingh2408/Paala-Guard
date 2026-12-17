"""Score one farm for one night.

Usage (from the repo root):
    python scripts/score_farm.py <lat> <lon> <night_date> <crop> <sowing_date> [--offset N]
Example:
    python scripts/score_farm.py 27.18 78.01 2026-12-10 potato 2026-10-20
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "agent"))

from paalaguard.crops import crop_stage, sensitivity  # noqa: E402
from paalaguard.rules import rule_risk_score  # noqa: E402
from paalaguard.weather import fetch_night_forecast  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(description="Paala Guard rule score for one farm and night")
    p.add_argument("lat", type=float)
    p.add_argument("lon", type=float)
    p.add_argument("night_date", help="YYYY-MM-DD (evening the night starts)")
    p.add_argument("crop")
    p.add_argument("sowing_date", help="YYYY-MM-DD")
    p.add_argument("--offset", type=float, default=0, help="farm offset, clamped -2..+2")
    a = p.parse_args()

    stage = crop_stage(a.crop, a.sowing_date, a.night_date)
    sens = sensitivity(a.crop, stage)
    forecast = fetch_night_forecast(a.lat, a.lon, a.night_date)
    if forecast is None:
        print("Weather fetch failed (Open-Meteo). No score.", file=sys.stderr)
        return 1

    r = rule_risk_score(forecast, sens, a.offset)
    print(f"night_date   {a.night_date}  ({forecast['source']}, {len(forecast['time'])} hours)")
    print(f"crop         {a.crop}, stage {stage}, sensitivity {sens}")
    print(f"min temp     {min(forecast['temperature_2m'])} C, min soil {min(forecast['soil_temperature_0cm'])} C")
    print(f"rule_points  {r['rule_points']}")
    print(f"score        {r['score']}  (offset {a.offset})")
    print(f"reasons      {', '.join(r['rule_reasons']) or '-'}")
    print(f"risk         {r['risk']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
