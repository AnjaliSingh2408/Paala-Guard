"""Crop stage and frost sensitivity (docs/contracts.md §4)."""
from datetime import date

# Days after sowing at which each stage starts.
# APPROXIMATE values for rabi crops in north India; tune with KVK / agronomy input.
STAGE_START_DAYS = {
    "potato":     {"vegetative": 0, "flowering": 45, "pod": 999},
    "mustard":    {"vegetative": 0, "flowering": 40, "pod": 70},
    "chickpea":   {"vegetative": 0, "flowering": 50, "pod": 80},
    "wheat":      {"vegetative": 0, "flowering": 85, "pod": 110},
    "tomato":     {"vegetative": 0, "flowering": 40, "pod": 70},
    "peas":       {"vegetative": 0, "flowering": 45, "pod": 70},
    "vegetables": {"vegetative": 0, "flowering": 40, "pod": 70},
}

CROPS = list(STAGE_START_DAYS)   # the crops sign-up offers, in button order

STAGE_SENSITIVE_CROPS = {"mustard", "chickpea"}
ALWAYS_SENSITIVE_CROPS = {"potato", "tomato", "peas", "vegetables"}


def _to_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)


def crop_stage(crop: str, sowing_date, night_date) -> str:
    """Return 'vegetative', 'flowering' or 'pod' for the crop on night_date."""
    if crop not in STAGE_START_DAYS:
        raise ValueError(f"unknown crop: {crop}")
    days = (_to_date(night_date) - _to_date(sowing_date)).days
    if days < 0:
        raise ValueError("night_date is before sowing_date")
    stage = "vegetative"
    for name, start in sorted(STAGE_START_DAYS[crop].items(), key=lambda kv: kv[1]):
        if days >= start:
            stage = name
    return stage


def sensitivity(crop: str, stage: str) -> float:
    if crop in ALWAYS_SENSITIVE_CROPS:
        return 1.0
    if crop in STAGE_SENSITIVE_CROPS:
        return 1.0 if stage in ("flowering", "pod") else 0.7
    if crop == "wheat":
        return 0.3
    raise ValueError(f"unknown crop: {crop}")
