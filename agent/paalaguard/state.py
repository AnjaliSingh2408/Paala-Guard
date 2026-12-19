"""LangGraph state for one farm and one night (docs/contracts.md §4, plus internal fields)."""
from typing import Optional, TypedDict


class FarmRunState(TypedDict, total=False):
    # --- contract fields ---
    farm_id: str
    night_date: str                 # YYYY-MM-DD, the evening the night starts
    farm: dict                      # the Farms item
    crop_stage: str                 # vegetative | flowering | pod
    sensitivity: float
    forecast: Optional[dict]        # Open-Meteo hourly data, 18:00-08:00 window
    rule_points: int
    rule_score: float
    rule_reasons: list[str]
    risk: str                       # NONE | WATCH | WARN (final, after LLM)
    llm_reasoning: Optional[str]
    advice_ids: list[str]
    message_hi: Optional[str]
    send: bool
    # --- internal ---
    started_at: float               # time.monotonic() at graph start (20 s budget)
    rule_risk: str                  # band from the rules alone
    weather_available: bool
    prior_runs: list[dict]          # last 3 Runs before night_date
    already_sent: bool              # a warning was already sent for this night
    existing_run: Optional[dict]
    message_key_list: list[str]
    morning_followup: bool
    sent_at: Optional[str]
    segments: list[str]             # the fixed sentences allowed in tonight's message
    compose_attempts: int
    guard_ok: bool
    guard_note: str
    hold_send: bool                 # quiet hours: log the decision, do not send
