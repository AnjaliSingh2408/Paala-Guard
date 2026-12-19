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


from paalaguard.crops import CROPS, STAGE_START_DAYS  # noqa: E402

EXPECTED = {   # docs/contracts.md §4
    "potato": (1.0, 1.0, 1.0), "tomato": (1.0, 1.0, 1.0), "peas": (1.0, 1.0, 1.0), "vegetables": (1.0, 1.0, 1.0),
    "mustard": (0.7, 1.0, 1.0), "chickpea": (0.7, 1.0, 1.0), "wheat": (0.3, 0.3, 0.3),
}


@pytest.mark.parametrize("crop", sorted(EXPECTED))
def test_sensitivity_for_every_crop_and_stage(crop):
    assert [sensitivity(crop, s) for s in ("vegetative", "flowering", "pod")] == list(EXPECTED[crop])


def test_every_signup_crop_has_a_sensitivity():
    assert sorted(CROPS) == sorted(EXPECTED)


@pytest.mark.parametrize("crop", sorted(STAGE_START_DAYS))
def test_stage_changes_exactly_on_its_start_day(crop):
    from datetime import date, timedelta
    sown = date(2025, 10, 1)
    for stage in ("flowering", "pod"):
        start = STAGE_START_DAYS[crop][stage]
        if start >= 999:
            continue                                                  # potato has no pod stage
        before = "vegetative" if stage == "flowering" else "flowering"
        assert crop_stage(crop, sown, sown + timedelta(days=start - 1)) == before
        assert crop_stage(crop, sown, sown + timedelta(days=start)) == stage
