"""LangGraph state for one farm and one night (docs/contracts.md §4)."""
from typing import Optional, TypedDict


class FarmRunState(TypedDict, total=False):
    farm_id: str
    night_date: str                 # YYYY-MM-DD, the evening the night starts
    farm: dict                      # the Farms item
    crop_stage: str                 # vegetative | flowering | pod
    sensitivity: float
    forecast: Optional[dict]        # Open-Meteo hourly data, 18:00-08:00 window
    rule_points: int
    rule_score: float
    rule_reasons: list[str]
    risk: str                       # NONE | WATCH | WARN
    llm_reasoning: Optional[str]
    advice_ids: list[str]
    message_hi: Optional[str]
    send: bool
