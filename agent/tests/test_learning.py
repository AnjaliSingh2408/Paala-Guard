"""Each learning rule in paalaguard/learning.py."""
import pytest

from paalaguard.learning import clamp, decide

N = "2026-01-12"


def fb(frost, night=N, **extra):
    return {"night_date": night, "frost_observed": frost, **extra}


def warn_history(*nights, frost=False, **extra):
    return [{"night_date": n, "risk": "WARN", "feedback": fb(frost, n, **extra)} for n in nights]


TWO_EARLIER_WARN = warn_history("2026-01-11", "2026-01-10")


# ---- rule 1: frost on a WATCH or NONE night -> +1, learn_earlier ----
@pytest.mark.parametrize("risk", ["NONE", "WATCH"])
def test_frost_on_watch_or_none_night_raises_offset(risk):
    d = decide(risk=risk, sensitivity=1.0, offset=0, feedback=fb(True))
    assert d["change"] == 1 and d["offset_after"] == 1 and d["learn_earlier"] is True


def test_frost_on_warn_night_changes_nothing():
    d = decide(risk="WARN", sensitivity=1.0, offset=0, feedback=fb(True))
    assert d["change"] == 0 and d["learn_earlier"] is False


def test_no_frost_on_none_or_watch_night_changes_nothing():
    for risk in ("NONE", "WATCH"):
        assert decide(risk=risk, sensitivity=0.7, offset=1, feedback=fb(False))["change"] == 0


def test_frost_raise_is_clamped_at_plus_two():
    d = decide(risk="NONE", sensitivity=1.0, offset=2, feedback=fb(True))
    assert d["change"] == 0 and d["offset_after"] == 2 and d["learn_earlier"] is True


# ---- rule 2: three WARN nights in a row without frost -> -1 ----
def test_three_warn_nights_without_frost_lower_offset():
    d = decide(risk="WARN", sensitivity=0.7, offset=0, feedback=fb(False), history=TWO_EARLIER_WARN)
    assert d["change"] == -1 and d["offset_after"] == -1


def test_sensitivity_one_crop_never_goes_below_zero():
    d = decide(risk="WARN", sensitivity=1.0, offset=0, feedback=fb(False), history=TWO_EARLIER_WARN)
    assert d["change"] == 0 and d["offset_after"] == 0


def test_sensitivity_one_crop_can_come_down_to_zero():
    d = decide(risk="WARN", sensitivity=1.0, offset=1, feedback=fb(False), history=TWO_EARLIER_WARN)
    assert d["change"] == -1 and d["offset_after"] == 0


def test_two_warn_nights_are_not_enough():
    d = decide(risk="WARN", sensitivity=0.7, offset=0, feedback=fb(False), history=TWO_EARLIER_WARN[:1])
    assert d["change"] == 0


def test_nights_must_be_consecutive():
    gap = warn_history("2026-01-11", "2026-01-08")
    assert decide(risk="WARN", sensitivity=0.7, offset=0, feedback=fb(False), history=gap)["change"] == 0


def test_streak_broken_by_frost_or_unanswered_or_other_risk():
    frost = TWO_EARLIER_WARN[:1] + warn_history("2026-01-10", frost=True)
    unanswered = TWO_EARLIER_WARN[:1] + warn_history("2026-01-10", frost=None)
    watch = TWO_EARLIER_WARN[:1] + [{"night_date": "2026-01-10", "risk": "WATCH", "feedback": fb(False, "2026-01-10")}]
    for history in (frost, unanswered, watch):
        assert decide(risk="WARN", sensitivity=0.7, offset=0, feedback=fb(False), history=history)["change"] == 0


def test_nights_already_used_for_a_decrease_do_not_count_again():
    used = warn_history("2026-01-11", "2026-01-10", offset_change=-1)
    assert decide(risk="WARN", sensitivity=0.7, offset=-1, feedback=fb(False), history=used)["change"] == 0


def test_decrease_is_clamped_at_minus_two():
    d = decide(risk="WARN", sensitivity=0.3, offset=-2, feedback=fb(False), history=TWO_EARLIER_WARN)
    assert d["change"] == 0 and d["offset_after"] == -2


# ---- rule 3: no reply after the second ask -> no change ----
def test_no_reply_changes_nothing():
    d = decide(risk="NONE", sensitivity=1.0, offset=0, feedback=fb(None, no_reply=True))
    assert d["change"] == 0 and d["reason"] == "no reply"


def test_unanswered_frost_changes_nothing():
    assert decide(risk="WATCH", sensitivity=1.0, offset=0, feedback=fb(None))["change"] == 0


# ---- rule 4: clamp ----
@pytest.mark.parametrize("value, expected", [(-5, -2), (-2, -2), (0.4, 0), (1, 1), (3, 2)])
def test_clamp(value, expected):
    assert clamp(value) == expected
