"""Advice library (non-chemical only) and per-farm filtering."""
import json
from functools import lru_cache
from pathlib import Path

LIBRARY_PATH = Path(__file__).resolve().parent / "data" / "advice_library.json"

# Fixed replies are sent on their own (e.g. to a spray/medicine question), never as frost advice.
FIXED_REPLY_IDS = {"ASK_KVK"}


@lru_cache(maxsize=1)
def load_library() -> list[dict]:
    return json.loads(LIBRARY_PATH.read_text(encoding="utf-8"))


def get_advice(advice_id: str) -> dict:
    for item in load_library():
        if item["advice_id"] == advice_id:
            return item
    raise KeyError(advice_id)


def _meets_requirements(farm: dict, requirements: list[str]) -> bool:
    # Each requirement is a boolean field on the Farms item ("irrigation", "livestock").
    return all(bool(farm.get(req)) for req in requirements)


def _crop_matches(farm: dict, crops: list[str]) -> bool:
    return "*" in crops or farm.get("crop") in crops


def allowed_advice(farm: dict, crop_stage: str) -> list[dict]:
    """Frost advice items this farm can actually follow.

    crop_stage is accepted for stage-specific advice later; no item uses it yet.
    """
    return [
        item for item in load_library()
        if item["advice_id"] not in FIXED_REPLY_IDS
        and _crop_matches(farm, item["crops"])
        and _meets_requirements(farm, item["requirements"])
    ]
