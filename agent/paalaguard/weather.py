"""Open-Meteo hourly data for one night: 18:00 on night_date to 08:00 next day (IST)."""
import logging
import time
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HISTORICAL_FORECAST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
VARIABLES = ["temperature_2m", "soil_temperature_0cm", "cloud_cover", "wind_speed_10m", "dew_point_2m"]
TIMEZONE = "Asia/Kolkata"
TIMEOUT_S = 10
RETRIES = 2


def today_ist() -> date:
    return datetime.now(ZoneInfo(TIMEZONE)).date()


def slice_night(hourly: dict, night_date: date) -> Optional[dict]:
    """Keep hours from 18:00 on night_date to 08:00 next day (inclusive).

    Returns {"time": [...], <var>: [...]} or None if any variable has no data.
    """
    start = datetime.combine(night_date, datetime.min.time()).replace(hour=18)
    end = start + timedelta(hours=14)  # 08:00 next day
    out = {"time": []}
    for v in VARIABLES:
        out[v] = []
    for i, t in enumerate(hourly.get("time", [])):
        ts = datetime.fromisoformat(t)
        if not (start <= ts <= end):
            continue
        values = [hourly.get(v, [None] * (i + 1))[i] for v in VARIABLES]
        if any(x is None for x in values):
            continue  # skip incomplete hours
        out["time"].append(t)
        for v, x in zip(VARIABLES, values):
            out[v].append(x)
    return out if out["time"] else None


def fetch_night_forecast(lat: float, lon: float, night_date, today: Optional[date] = None,
                         timeout_s: float = TIMEOUT_S, retries: int = RETRIES) -> Optional[dict]:
    """Return the night's hourly data, or None on any failure."""
    night = night_date if isinstance(night_date, date) else date.fromisoformat(night_date)
    today = today or today_ist()
    past = night < today
    url = HISTORICAL_FORECAST_URL if past else FORECAST_URL
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": ",".join(VARIABLES),
        "timezone": TIMEZONE,
        "start_date": night.isoformat(),
        "end_date": (night + timedelta(days=1)).isoformat(),
    }
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, timeout=timeout_s)
            resp.raise_for_status()
            data = slice_night(resp.json().get("hourly", {}), night)
            if data is None:
                log.warning("open-meteo returned no usable hours for %s", night)
                return None
            data["source"] = "historical_forecast" if past else "forecast"
            return data
        except (requests.RequestException, ValueError) as exc:
            log.warning("open-meteo attempt %d failed: %s", attempt + 1, exc)
            if attempt < retries:
                time.sleep(1 + attempt)
    return None
