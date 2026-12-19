import pytest

from paalaguard.rules import risk_band, rule_risk_score

HOURS = 15  # 18:00 to 08:00 inclusive


def night(temp=1.5, soil=0.5, cloud=5, wind=3, dew_gap=1.0):
    """Flat night: same values every hour."""
    return {
        "temperature_2m": [temp] * HOURS,
        "soil_temperature_0cm": [soil] * HOURS,
        "cloud_cover": [cloud] * HOURS,
        "wind_speed_10m": [wind] * HOURS,
        "dew_point_2m": [temp - dew_gap] * HOURS,
    }


CLEAR_CALM_COLD = night()                                              # 3+2+2+2+1 = 10
CLOUDY_WINDY = night(temp=8, soil=7, cloud=90, wind=20, dew_gap=5)     # 0


def test_clear_calm_cold_night_on_potato_is_warn():
    r = rule_risk_score(CLEAR_CALM_COLD, sensitivity=1.0)
    assert r["rule_points"] == 10
    assert r["score"] == 10
    assert r["risk"] == "WARN"
    assert r["rule_reasons"] == ["min 2C", "soil 0C", "clear sky", "calm wind", "small dew gap"]


def test_same_night_on_wheat_is_none():
    r = rule_risk_score(CLEAR_CALM_COLD, sensitivity=0.3)
    assert r["score"] == 3.0
    assert r["risk"] == "NONE"


def test_cloudy_windy_night_is_none():
    r = rule_risk_score(CLOUDY_WINDY, sensitivity=1.0)
    assert r["rule_points"] == 0
    assert r["rule_reasons"] == []
    assert r["risk"] == "NONE"


def test_mustard_vegetative_is_watch():
    # 2 (min 3C) + 2 (soil) + 2 (clear) + 2 (calm) = 8 x 0.7 = 5.6
    r = rule_risk_score(night(temp=3, soil=1, dew_gap=3), sensitivity=0.7)
    assert r["rule_points"] == 8
    assert r["score"] == 5.6
    assert r["risk"] == "WATCH"


def test_positive_offset_moves_watch_to_warn():
    f = night(temp=3, soil=5, cloud=50, wind=3, dew_gap=1)  # 2 + 2 + 1 = 5
    assert rule_risk_score(f, 1.0, offset=0)["risk"] == "WATCH"
    assert rule_risk_score(f, 1.0, offset=2)["risk"] == "WARN"


def test_negative_offset_moves_warn_to_watch():
    f = night(temp=3, soil=5, dew_gap=1)  # 2 + 2 + 2 + 1 = 7
    assert rule_risk_score(f, 1.0, offset=0)["risk"] == "WARN"
    assert rule_risk_score(f, 1.0, offset=-2)["risk"] == "WATCH"


def test_offset_is_clamped():
    f = night(temp=10, soil=10, cloud=50, wind=20, dew_gap=5)  # 0 points
    assert rule_risk_score(f, 1.0, offset=9)["score"] == 2
    assert rule_risk_score(f, 1.0, offset=-9)["score"] == -2


@pytest.mark.parametrize("temp,points", [(2.0, 3), (2.1, 2), (4.0, 2), (4.1, 0)])
def test_temperature_boundaries(temp, points):
    f = night(temp=temp, soil=10, cloud=50, wind=20, dew_gap=5)
    assert rule_risk_score(f, 1.0)["rule_points"] == points


@pytest.mark.parametrize(
    "kwargs,points",
    [
        ({"soil": 1.0}, 2), ({"soil": 1.1}, 0),
        ({"cloud": 19.9}, 2), ({"cloud": 20}, 0),
        ({"wind": 6.9}, 2), ({"wind": 7}, 0),
        ({"dew_gap": 2.0}, 1), ({"dew_gap": 2.1}, 0),
    ],
)
def test_other_rule_boundaries(kwargs, points):
    base = {"temp": 10, "soil": 10, "cloud": 50, "wind": 20, "dew_gap": 5}
    base.update(kwargs)
    assert rule_risk_score(night(**base), 1.0)["rule_points"] == points


@pytest.mark.parametrize(
    "score,band", [(3.99, "NONE"), (4, "WATCH"), (6.99, "WATCH"), (7, "WARN"), (-2, "NONE")]
)
def test_band_boundaries(score, band):
    assert risk_band(score) == band


ZERO = {"temp": 10, "soil": 10, "cloud": 50, "wind": 20, "dew_gap": 5}   # scores 0 points


@pytest.mark.parametrize("change, points, reason", [
    ({"temp": 1.0}, 3, "min 1C"),          # min temp <= 2 C: +3
    ({"temp": 3.0}, 2, "min 3C"),          # min temp <= 4 C: +2
    ({"soil": 0.0}, 2, "soil 0C"),         # min soil <= 1 C: +2
    ({"cloud": 10}, 2, "clear sky"),       # average cloud < 20 %: +2
    ({"wind": 3}, 2, "calm wind"),         # average wind < 7 km/h: +2
    ({"dew_gap": 1.0}, 1, "small dew gap"),  # average temp - dew point <= 2 C: +1
])
def test_each_rule_point_alone(change, points, reason):
    r = rule_risk_score(night(**(ZERO | change)), 1.0)
    assert r["rule_points"] == points and r["rule_reasons"] == [reason]


@pytest.mark.parametrize("score, band", [(3.9, "NONE"), (4, "WATCH"), (6, "WATCH"), (7, "WARN")])
def test_bands_at_3_9_4_6_7(score, band):
    assert risk_band(score) == band


@pytest.mark.parametrize("sensitivity_value, offset, score", [(1.0, 1, 6.0), (0.7, 1, 4.5), (0.3, -1, 0.5)])
def test_score_is_points_times_sensitivity_plus_offset(sensitivity_value, offset, score):
    f = night(temp=3, soil=5, cloud=50, wind=3, dew_gap=1)              # 2 + 2 + 1 = 5 points
    assert rule_risk_score(f, sensitivity_value, offset=offset)["score"] == score
