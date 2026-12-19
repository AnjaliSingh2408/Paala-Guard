"""Backtest with small hand-made hourly data (no network)."""
import json
from datetime import date, datetime, timedelta

import pytest

from paalaguard import backtest
from paalaguard.backtest import ARCHIVE_URL, FROST_C, TRUTH_LABEL, era5_night_min, evaluate, outcome
from paalaguard.weather import HISTORICAL_FORECAST_URL

START, END = date(2026, 1, 1), date(2026, 1, 5)
COLD = {"temperature_2m": 1.0, "soil_temperature_0cm": 0.5, "cloud_cover": 5, "wind_speed_10m": 3, "dew_point_2m": 0.0}
MILD = {"temperature_2m": 9.0, "soil_temperature_0cm": 8.0, "cloud_cover": 90, "wind_speed_10m": 15, "dew_point_2m": 3.0}


def hours(start=START, end=END):
    t = datetime.combine(start, datetime.min.time())
    while t <= datetime.combine(end + timedelta(days=1), datetime.min.time()).replace(hour=23):
        yield t
        t += timedelta(hours=1)


def in_night(t: datetime, night: date) -> bool:
    s = datetime.combine(night, datetime.min.time()).replace(hour=18)
    return s <= t <= s + timedelta(hours=14)


def forecast_series(nights: dict) -> dict:
    """nights: {date: COLD|MILD}; other hours are MILD."""
    out = {"time": []} | {k: [] for k in COLD}
    for t in hours():
        weather = next((w for n, w in nights.items() if in_night(t, n)), MILD)
        out["time"].append(t.strftime("%Y-%m-%dT%H:%M"))
        for k in COLD:
            out[k].append(weather[k])
    return out


def era5_series(mins: dict) -> dict:
    """mins: {date: night minimum or None (no data)}; other hours 10 C."""
    out = {"time": [], "temperature_2m": []}
    for t in hours():
        night = next((n for n in mins if in_night(t, n)), None)
        if night is not None and mins[night] is None:
            continue                                   # a gap in ERA5 for that night
        out["time"].append(t.strftime("%Y-%m-%dT%H:%M"))
        out["temperature_2m"].append(mins[night] + (0 if t.hour == 6 else 3) if night is not None else 10.0)
    return out


# Jan 1: cold forecast, ERA5 1.0  -> potato caught,       wheat missed
# Jan 2: cold forecast, ERA5 4.0  -> potato false alarm,  wheat quiet
# Jan 3: mild forecast, ERA5 2.0  -> potato missed,       wheat missed  (2.0 counts: <= 2 C)
# Jan 4: mild forecast, ERA5 gap  -> skipped
# Jan 5: mild forecast, ERA5 8.0  -> quiet for both
FORECAST = forecast_series({date(2026, 1, 1): COLD, date(2026, 1, 2): COLD})
ERA5 = era5_series({date(2026, 1, 1): 1.0, date(2026, 1, 2): 4.0, date(2026, 1, 3): 2.0,
                    date(2026, 1, 4): None, date(2026, 1, 5): 8.0})


def test_counts_per_crop_and_per_night():
    r = evaluate(FORECAST, ERA5, START, END, "Agra")
    assert r["nights"] == 4 and r["skipped_nights"] == ["2026-01-04"]
    assert r["caught"] == {"potato": 1, "wheat": 0}
    assert r["missed"] == {"potato": 1, "wheat": 2}
    assert r["false_alarms"] == {"potato": 1, "wheat": 0}
    assert r["quiet_ok"] == {"potato": 1, "wheat": 2}
    potato = {n["night_date"]: n for n in r["per_night"] if n["crop"] == "potato"}
    assert potato["2026-01-01"] == {"night_date": "2026-01-01", "crop": "potato", "score": 10.0, "risk": "WARN",
                                    "era5_min_c": 1.0, "proxy_frost": True, "outcome": "caught"}
    wheat_jan1 = next(n for n in r["per_night"] if n["crop"] == "wheat" and n["night_date"] == "2026-01-01")
    assert wheat_jan1["score"] == 3.0 and wheat_jan1["risk"] == "NONE"      # 10 points x 0.3


def test_file_shape_and_proxy_label():
    r = evaluate(FORECAST, ERA5, START, END, "Agra")
    for key in ("district", "period", "truth_source", "nights", "caught", "missed", "false_alarms", "quiet_ok", "per_night"):
        assert key in r
    assert r["period"] == {"from": "2026-01-01", "to": "2026-01-05"}
    assert TRUTH_LABEL == "reanalysis proxy, not field observations"
    assert TRUTH_LABEL in r["truth_source"] and r["truth_label"] == TRUTH_LABEL
    assert r["crops"] == {"potato": 1.0, "wheat": 0.3}
    json.dumps(r)                                                             # serialisable as is


def test_era5_window_is_18_to_08_and_threshold_is_inclusive():
    night = date(2026, 1, 1)
    hourly = {"time": ["2026-01-01T17:00", "2026-01-01T18:00", "2026-01-02T08:00", "2026-01-02T09:00"],
              "temperature_2m": [-5.0, 3.0, 2.5, -9.0]}
    assert era5_night_min(hourly, night) == 2.5                               # 17:00 and 09:00 are outside
    assert era5_night_min({"time": [], "temperature_2m": []}, night) is None
    assert FROST_C == 2.0
    assert outcome(True, True) == "caught" and outcome(False, True) == "missed"
    assert outcome(True, False) == "false_alarms" and outcome(False, False) == "quiet_ok"


def test_watch_is_not_a_warning():
    watch_night = {"temperature_2m": 3.5, "soil_temperature_0cm": 3.0, "cloud_cover": 10, "wind_speed_10m": 3,
                   "dew_point_2m": 2.5}                                       # 2 + 0 + 2 + 2 + 1 = 7 points
    f = forecast_series({date(2026, 1, 1): watch_night})
    r = evaluate(f, ERA5, date(2026, 1, 1), date(2026, 1, 1), "Agra", crops={"mustard": 0.7})
    row = r["per_night"][0]
    assert row["risk"] == "WATCH" and row["outcome"] == "missed"              # 4.9: WATCH, frost by proxy


# ---------- fetching and the cache ----------
class FakeResponse:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return self.data


def test_run_uses_both_apis_once_then_the_cache(tmp_path):
    calls = []

    def get(url, params, timeout):
        calls.append((url, params))
        return FakeResponse({"hourly": FORECAST if url == HISTORICAL_FORECAST_URL else ERA5})

    r1 = backtest.run("Agra", 27.1523, 77.8647, START, END, tmp_path, get=get)
    assert [u for u, _ in calls] == [HISTORICAL_FORECAST_URL, ARCHIVE_URL]
    era_params = calls[1][1]
    assert era_params["models"] == "era5" and era_params["hourly"] == "temperature_2m"
    assert era_params["end_date"] == "2026-01-06" and era_params["timezone"] == "Asia/Kolkata"
    assert calls[0][1]["hourly"] == "temperature_2m,soil_temperature_0cm,cloud_cover,wind_speed_10m,dew_point_2m"
    r2 = backtest.run("Agra", 27.1523, 77.8647, START, END, tmp_path, get=lambda *a, **k: pytest.fail("not cached"))
    assert r1 == r2 and r1["location"] == {"lat": 27.1523, "lon": 77.8647}
    assert len(list(tmp_path.glob("*.json"))) == 2


def test_failed_answers_are_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(backtest.time, "sleep", lambda s: None)
    answers = iter([FakeResponse({}, 500), FakeResponse({"error": True, "reason": "limit"}),
                    FakeResponse({}, 503)])
    with pytest.raises(RuntimeError):
        backtest.fetch_hourly(ARCHIVE_URL, 1, 2, START, END, ["temperature_2m"], tmp_path,
                              get=lambda *a, **k: next(answers))
    assert list(tmp_path.glob("*.json")) == []
