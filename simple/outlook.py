"""7-night frost outlook: one Open-Meteo request, then the agent's own rules for each night.

Display only. It never sends email, never writes a Run, and does not use the LLM; the evening check
(the agent's graph) is still the only thing that decides and warns. Results are cached for 30 minutes.
"""
import logging
import time
from datetime import date, timedelta

import requests

from paalaguard import weather
from paalaguard.crops import crop_stage, sensitivity
from paalaguard.rules import forecast_summary, rule_risk_score

log = logging.getLogger(__name__)
NIGHTS = 7
CACHE_S = 30 * 60
_cache: dict[tuple, tuple[float, list]] = {}


def fetch_week(lat: float, lon: float, start: date) -> dict | None:
    params = {"latitude": lat, "longitude": lon, "hourly": ",".join(weather.VARIABLES),
              "timezone": weather.TIMEZONE, "start_date": start.isoformat(),
              "end_date": (start + timedelta(days=NIGHTS)).isoformat()}
    try:
        resp = requests.get(weather.FORECAST_URL, params=params, timeout=10)
        resp.raise_for_status()
        return resp.json().get("hourly")
    except (requests.RequestException, ValueError) as exc:
        log.warning("outlook fetch failed: %s", exc)
        return None


def nights(farm: dict, start: date) -> list[dict] | None:
    """[{night_date, risk, score, min_temp_c}] for 7 nights from start, or None if the forecast failed."""
    key = (round(farm["lat"], 3), round(farm["lon"], 3), farm["crop"], farm["sowing_date"], start.isoformat())
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    hourly = fetch_week(farm["lat"], farm["lon"], start)
    if not hourly:
        return None
    out = []
    for i in range(NIGHTS):
        night = start + timedelta(days=i)
        data = weather.slice_night(hourly, night)
        if data is None:
            continue
        try:
            sens = sensitivity(farm["crop"], crop_stage(farm["crop"], farm["sowing_date"], night))
        except ValueError:          # night before sowing
            sens = 0.0
        r = rule_risk_score(data, sens, 0)
        out.append({"night_date": night.isoformat(), "risk": r["risk"], "score": r["score"],
                    "min_temp_c": forecast_summary(data)["min_temp_c"]})
    _cache[key] = (time.monotonic(), out)
    return out
