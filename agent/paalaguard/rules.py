"""Rule-based frost risk (docs/contracts.md §4). Pure functions, no I/O."""
from statistics import mean

OFFSET_MIN, OFFSET_MAX = -2, 2


def risk_band(score: float) -> str:
    if score >= 7:
        return "WARN"
    if score >= 4:
        return "WATCH"
    return "NONE"


def rule_risk_score(forecast: dict, sensitivity: float, offset: float = 0) -> dict:
    """forecast: hourly lists for the night window (see weather.slice_night)."""
    temps = forecast["temperature_2m"]
    soil = forecast["soil_temperature_0cm"]
    cloud = forecast["cloud_cover"]
    wind = forecast["wind_speed_10m"]
    dew = forecast["dew_point_2m"]

    points = 0
    reasons = []

    min_t = min(temps)
    if min_t <= 2:
        points += 3
        reasons.append(f"min {round(min_t)}C")
    elif min_t <= 4:
        points += 2
        reasons.append(f"min {round(min_t)}C")

    min_soil = min(soil)
    if min_soil <= 1:
        points += 2
        reasons.append(f"soil {round(min_soil)}C")

    if mean(cloud) < 20:
        points += 2
        reasons.append("clear sky")

    if mean(wind) < 7:
        points += 2
        reasons.append("calm wind")

    if mean(t - d for t, d in zip(temps, dew)) <= 2:
        points += 1
        reasons.append("small dew gap")

    offset = max(OFFSET_MIN, min(OFFSET_MAX, offset))
    score = round(points * sensitivity + offset, 2)
    return {"rule_points": points, "score": score, "rule_reasons": reasons, "risk": risk_band(score)}


def forecast_summary(forecast: dict) -> dict:
    """Runs.forecast_summary (docs/contracts.md §1.2)."""
    t, dp = forecast["temperature_2m"], forecast["dew_point_2m"]
    return {
        "min_temp_c": round(min(t), 1),
        "min_soil_temp_c": round(min(forecast["soil_temperature_0cm"]), 1),
        "avg_cloud_pct": round(mean(forecast["cloud_cover"]), 1),
        "avg_wind_kmh": round(mean(forecast["wind_speed_10m"]), 1),
        "avg_dew_gap_c": round(mean(a - b for a, b in zip(t, dp)), 1),
    }


RISK_ORDER = {"NONE": 0, "WATCH": 1, "WARN": 2}


def max_risk(a: str, b: str) -> str:
    """The LLM may raise risk, never lower it."""
    return a if RISK_ORDER[a] >= RISK_ORDER[b] else b
