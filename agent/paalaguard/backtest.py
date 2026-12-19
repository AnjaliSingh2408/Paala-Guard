"""Backtest of the frost rules for one district against a reanalysis proxy.

Prediction: Open-Meteo Historical Forecast API, hourly (same fields as weather.py), night window
18:00 on night_date to 08:00 next day IST -> rules.rule_risk_score with the crop's sensitivity
(potato 1.0, wheat 0.3), offset 0. Predicted frost = WARN (WATCH counts as "not warned").

Truth proxy: Open-Meteo Historical Weather API (archive-api.open-meteo.com/v1/archive, models=era5),
minimum temperature_2m in the same window <= 2 C.
This is a REANALYSIS PROXY, NOT FIELD OBSERVATIONS: ERA5 is a ~25-30 km grid of 2 m air temperature.
Ground frost on leaves can form when the air at 2 m is above 2 C, and a cold field can differ from its
grid cell. Nothing here says that frost was observed on a farm.

Outcomes per night and crop:
  caught        WARN and proxy frost
  missed        not WARN and proxy frost
  false_alarms  WARN and no proxy frost
  quiet_ok      not WARN and no proxy frost
Nights with missing data in either source are skipped and listed.

The Historical Forecast API stitches the first hours of past model runs, so it is closer to what
happened than a 16:30 forecast for the night would be. Real-time results would likely be somewhat worse.
"""
import hashlib
import json
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

import requests

from .rules import rule_risk_score
from .weather import HISTORICAL_FORECAST_URL, RETRIES, TIMEOUT_S, TIMEZONE, VARIABLES, slice_night

log = logging.getLogger(__name__)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
CROPS = {"potato": 1.0, "wheat": 0.3}          # sensitivity used for each crop (offset 0)
FROST_C = 2.0
TRUTH_LABEL = "reanalysis proxy, not field observations"
TRUTH_SOURCE = (f"Open-Meteo Historical Weather API (ERA5): minimum temperature_2m 18:00-08:00 IST "
                f"<= {FROST_C:g} C ({TRUTH_LABEL})")
PREDICTION_SOURCE = ("Open-Meteo Historical Forecast API, hourly temperature_2m, soil_temperature_0cm, "
                     "cloud_cover, wind_speed_10m, dew_point_2m; rule score with offset 0; WARN = predicted frost")
OUTCOMES = ("caught", "missed", "false_alarms", "quiet_ok")


# ---------- pure functions (tested with sample data) ----------
def night_dates(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def era5_night_min(hourly: dict, night: date) -> Optional[float]:
    """Minimum temperature_2m from 18:00 on night to 08:00 next day, or None if no hours."""
    start = datetime.combine(night, datetime.min.time()).replace(hour=18)
    end = start + timedelta(hours=14)
    values = [t for ts, t in zip(hourly.get("time", []), hourly.get("temperature_2m", []))
              if t is not None and start <= datetime.fromisoformat(ts) <= end]
    return min(values) if values else None


def outcome(warned: bool, proxy_frost: bool) -> str:
    if warned:
        return "caught" if proxy_frost else "false_alarms"
    return "missed" if proxy_frost else "quiet_ok"


def evaluate(forecast_hourly: dict, era5_hourly: dict, start: date, end: date, district: str,
             crops: dict[str, float] = CROPS) -> dict:
    """Build the backtest file (see docs/contracts.md §3.12) from two hourly series."""
    counts = {o: {crop: 0 for crop in crops} for o in OUTCOMES}
    per_night, skipped, used = [], [], 0
    for night in night_dates(start, end):
        window = slice_night(forecast_hourly, night)
        era5 = era5_night_min(era5_hourly, night)
        if window is None or era5 is None:
            skipped.append(night.isoformat())
            continue
        used += 1
        proxy_frost = era5 <= FROST_C
        for crop, sens in crops.items():
            r = rule_risk_score(window, sens, 0)
            o = outcome(r["risk"] == "WARN", proxy_frost)
            counts[o][crop] += 1
            per_night.append({"night_date": night.isoformat(), "crop": crop, "score": r["score"], "risk": r["risk"],
                              "era5_min_c": round(era5, 1), "proxy_frost": proxy_frost, "outcome": o})
    return {
        "district": district,
        "period": {"from": start.isoformat(), "to": end.isoformat()},
        "truth_source": TRUTH_SOURCE,
        "truth_label": TRUTH_LABEL,
        "prediction_source": PREDICTION_SOURCE,
        "crops": dict(crops),
        "nights": used,
        **counts,
        "skipped_nights": skipped,
        "per_night": per_night,
    }


# ---------- fetching with a file cache ----------
def cached_get(url: str, params: dict, cache_dir: Path, get: Callable = requests.get) -> Optional[dict]:
    """GET JSON with a file cache (one file per URL + params), 2 retries, weather.py's timeout."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()[:16]
    path = cache_dir / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    for attempt in range(RETRIES + 1):
        try:
            resp = get(url, params=params, timeout=TIMEOUT_S)
            resp.raise_for_status()
            data = resp.json()
            if "hourly" not in data:
                raise ValueError(f"no hourly data: {str(data)[:200]}")
            path.write_text(json.dumps(data), encoding="utf-8")   # only good answers are cached
            return data
        except (requests.RequestException, ValueError) as exc:
            log.warning("%s attempt %d failed: %s", url, attempt + 1, exc)
            if attempt < RETRIES:
                time.sleep(1 + attempt)
    return None


def fetch_hourly(url: str, lat: float, lon: float, start: date, end: date, variables: list[str],
                 cache_dir: Path, extra: Optional[dict] = None, get: Callable = requests.get) -> dict:
    """One request for the whole period (end + 1 day, so the last night's morning is included)."""
    params = {"latitude": lat, "longitude": lon, "hourly": ",".join(variables), "timezone": TIMEZONE,
              "start_date": start.isoformat(), "end_date": (end + timedelta(days=1)).isoformat(), **(extra or {})}
    data = cached_get(url, params, cache_dir, get)
    if data is None:
        raise RuntimeError(f"no data from {url} after {RETRIES + 1} tries")
    return data["hourly"]


def run(district: str, lat: float, lon: float, start: date, end: date, cache_dir: Path,
        get: Callable = requests.get) -> dict:
    forecast = fetch_hourly(HISTORICAL_FORECAST_URL, lat, lon, start, end, VARIABLES, cache_dir, get=get)
    era5 = fetch_hourly(ARCHIVE_URL, lat, lon, start, end, ["temperature_2m"], cache_dir,
                        extra={"models": "era5"}, get=get)
    result = evaluate(forecast, era5, start, end, district)
    result["location"] = {"lat": lat, "lon": lon}
    return result
