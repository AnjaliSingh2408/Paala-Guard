import pytest

from paalaguard.crops import crop_stage, sensitivity


def test_mustard_stages():
    assert crop_stage("mustard", "2026-10-25", "2026-11-20") == "vegetative"   # day 26
    assert crop_stage("mustard", "2026-10-25", "2026-12-10") == "flowering"    # day 46
    assert crop_stage("mustard", "2026-10-25", "2027-01-10") == "pod"          # day 77


@pytest.mark.parametrize(
    "crop,stage,expected",
    [
        ("potato", "vegetative", 1.0),
        ("mustard", "flowering", 1.0), ("mustard", "pod", 1.0), ("mustard", "vegetative", 0.7),
        ("chickpea", "flowering", 1.0), ("chickpea", "vegetative", 0.7),
        ("tomato", "vegetative", 1.0), ("peas", "pod", 1.0), ("vegetables", "flowering", 1.0),
        ("wheat", "flowering", 0.3),
    ],
)
def test_sensitivity(crop, stage, expected):
    assert sensitivity(crop, stage) == expected


def test_unknown_crop_and_bad_dates():
    with pytest.raises(ValueError):
        sensitivity("rice", "vegetative")
    with pytest.raises(ValueError):
        crop_stage("potato", "2026-12-10", "2026-12-01")
