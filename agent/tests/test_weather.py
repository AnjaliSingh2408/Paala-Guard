from datetime import date

from paalaguard.weather import VARIABLES, fetch_night_forecast, slice_night


def two_days_hourly():
    times = [f"2026-12-{d:02d}T{h:02d}:00" for d in (10, 11) for h in range(24)]
    data = {"time": times}
    for v in VARIABLES:
        data[v] = [1.0] * len(times)
    return data


def test_slice_keeps_18_to_08():
    out = slice_night(two_days_hourly(), date(2026, 12, 10))
    assert out["time"][0] == "2026-12-10T18:00"
    assert out["time"][-1] == "2026-12-11T08:00"
    assert len(out["time"]) == 15


def test_slice_skips_missing_hours():
    hourly = two_days_hourly()
    hourly["soil_temperature_0cm"][18] = None  # 2026-12-10T18:00
    out = slice_night(hourly, date(2026, 12, 10))
    assert out["time"][0] == "2026-12-10T19:00"


def test_fetch_returns_none_on_network_failure(monkeypatch):
    import requests
    import paalaguard.weather as w

    def boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(w.requests, "get", boom)
    monkeypatch.setattr(w.time, "sleep", lambda s: None)
    assert fetch_night_forecast(27.18, 78.01, "2026-12-10", today=date(2026, 12, 17)) is None


def test_fetch_picks_historical_for_past_dates(monkeypatch):
    import paalaguard.weather as w
    seen = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"hourly": two_days_hourly()}

    def fake_get(url, params, timeout):
        seen["url"], seen["timeout"] = url, timeout
        return Resp()

    monkeypatch.setattr(w.requests, "get", fake_get)
    out = fetch_night_forecast(27.18, 78.01, "2026-12-10", today=date(2026, 12, 17))
    assert seen["url"] == w.HISTORICAL_FORECAST_URL
    assert seen["timeout"] == 10
    assert out["source"] == "historical_forecast"
