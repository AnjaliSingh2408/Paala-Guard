"""Evening graph: decide tonight's frost risk for one farm.

load_farm -> fetch_forecast -> rule_risk_score -> llm_assess -> route
  NONE  -> log_decision -> END
  WATCH -> log_decision (morning_followup) -> END
  WARN  -> select_advice -> compose_message -> guard_check -> log_decision -> END
load_farm goes straight to END when a warning was already sent for this night.

Fail safe: weather missing -> rules-only with the fallback_weather template;
LLM missing/invalid -> rule risk, llm_reasoning "rules only (LLM unavailable)".
Budget: whole graph < 20 s (weather 4 s x 2 tries, Bedrock <= 8 s per call).
"""
import json
import logging
import os
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from langgraph.graph import END, START, StateGraph

from .. import strings, weather
from ..crops import crop_stage, sensitivity
from ..rules import forecast_summary, max_risk, rule_risk_score as score_rules
from ..state import FarmRunState
from ..store import AlreadySent, get_store

log = logging.getLogger(__name__)

TOTAL_BUDGET_S = 20.0
WEATHER_TIMEOUT_S = 4
WEATHER_RETRIES = 1
BEDROCK_TIMEOUT_S = 8
MIN_LLM_TIME_S = 3.0          # do not start a Bedrock call with less time than this left
SEND_WHEN_WEATHER_MISSING = True   # send the fixed fallback_weather text when Open-Meteo fails
RULES_ONLY = "rules only (LLM unavailable)"
REGION = os.environ.get("AWS_REGION", "us-east-1")
IST = ZoneInfo("Asia/Kolkata")


class FarmNotFound(Exception):
    pass


def _left(state: FarmRunState) -> float:
    return TOTAL_BUDGET_S - (time.monotonic() - state["started_at"])


# ---------------- nodes ----------------
def load_farm(state: FarmRunState) -> dict:
    store = get_store()
    farm = store.get_farm(state["farm_id"])
    if not farm:
        raise FarmNotFound(state["farm_id"])
    existing = store.get_run(state["farm_id"], state["night_date"])
    return {
        "farm": farm,
        "existing_run": existing,
        "already_sent": bool(existing and existing.get("sent")),
        "prior_runs": store.recent_runs(state["farm_id"], state["night_date"], 3),
    }


def fetch_forecast(state: FarmRunState) -> dict:
    farm = state["farm"]
    forecast = weather.fetch_night_forecast(
        farm["lat"], farm["lon"], state["night_date"],
        timeout_s=WEATHER_TIMEOUT_S, retries=WEATHER_RETRIES,
    )
    return {"forecast": forecast, "weather_available": forecast is not None}


def rule_risk_score(state: FarmRunState) -> dict:
    farm = state["farm"]
    try:
        stage = crop_stage(farm["crop"], farm["sowing_date"], state["night_date"])
        sens = sensitivity(farm["crop"], stage)
    except ValueError:  # night before sowing, or unknown crop
        stage, sens = "vegetative", 0.0
    if not state["weather_available"]:
        # Rules cannot score without data. Risk is unknown, so treat it as WATCH (never "safe").
        return {"crop_stage": stage, "sensitivity": sens, "rule_points": 0, "rule_score": 0.0,
                "rule_reasons": ["weather unavailable"], "rule_risk": "WATCH", "risk": "WATCH"}
    r = score_rules(state["forecast"], sens, farm.get("offset", 0))
    return {"crop_stage": stage, "sensitivity": sens, "rule_points": r["rule_points"],
            "rule_score": r["score"], "rule_reasons": r["rule_reasons"],
            "rule_risk": r["risk"], "risk": r["risk"]}


# ----- LLM -----
SYSTEM_PROMPT = (
    "You review a rule-based frost risk decision for one farm in north India for tonight. "
    "Risk levels in order: NONE < WATCH < WARN. You may keep or RAISE the rule risk, never lower it. "
    "Raise it only with a concrete reason from the inputs (for example a crop stage that is very "
    "sensitive, or recent nights where frost was observed). Do not give farming advice and never "
    "mention chemicals or doses. Answer with ONLY a JSON object, no other text: "
    '{"risk": "NONE|WATCH|WARN", "reasoning": "<one or two short English sentences>"}'
)


def make_llm(model_id: str, timeout_s: float):
    """Separate function so tests can replace it."""
    import boto3
    from botocore.config import Config
    from langchain_aws import ChatBedrockConverse

    cfg = Config(connect_timeout=1, read_timeout=timeout_s, retries={"total_max_attempts": 1})  # no hidden retries
    client = boto3.client("bedrock-runtime", region_name=REGION, config=cfg)
    return ChatBedrockConverse(model_id=model_id, client=client, temperature=0, max_tokens=300)


def _llm_input(state: FarmRunState) -> str:
    farm = state["farm"]
    prior = [{"night_date": r.get("night_date"), "risk": r.get("risk"), "sent": r.get("sent")}
             for r in state.get("prior_runs", [])]
    return json.dumps({
        "rule_risk": state["rule_risk"], "rule_score": state["rule_score"],
        "rule_reasons": state["rule_reasons"], "crop": farm["crop"], "crop_stage": state["crop_stage"],
        "sensitivity": state["sensitivity"], "irrigation": bool(farm.get("irrigation")),
        "farm_offset": farm.get("offset", 0), "last_3_runs": prior,
    })


def parse_llm_json(text: str) -> tuple[str, str]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no JSON object in LLM output")
    data = json.loads(match.group(0))
    risk, reasoning = data.get("risk"), data.get("reasoning")
    if risk not in ("NONE", "WATCH", "WARN") or not isinstance(reasoning, str) or not reasoning.strip():
        raise ValueError("LLM JSON has wrong fields")
    return risk, reasoning.strip()[:500]


def _error_code(exc: Exception) -> str:
    code = getattr(exc, "response", {}).get("Error", {}).get("Code", "") if hasattr(exc, "response") else ""
    return code or type(exc).__name__ + " " + str(exc)[:200]


def _is_model_access_error(exc: Exception) -> bool:
    code = _error_code(exc)
    return "ValidationException" in code or "AccessDenied" in code


def _content_text(msg) -> str:
    content = getattr(msg, "content", msg)
    if isinstance(content, list):  # Converse content blocks
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content)


def llm_assess(state: FarmRunState) -> dict:
    rules_only = {"llm_reasoning": RULES_ONLY, "risk": state["rule_risk"]}
    if not state["weather_available"]:
        return {"llm_reasoning": "rules only (weather unavailable)"}
    models = [m for m in (os.environ.get("BEDROCK_MODEL_ID"), os.environ.get("BEDROCK_FALLBACK_MODEL_ID")) if m]
    messages = [("system", SYSTEM_PROMPT), ("human", _llm_input(state))]
    for i, model_id in enumerate(models[:2]):
        left = _left(state) - 1.0          # keep 1 s for logging the decision
        if left < MIN_LLM_TIME_S:
            log.warning("no time left for Bedrock (%.1f s)", left)
            return rules_only
        try:
            out = make_llm(model_id, min(BEDROCK_TIMEOUT_S, left)).invoke(messages)
            llm_risk, reasoning = parse_llm_json(_content_text(out))
            return {"risk": max_risk(state["rule_risk"], llm_risk), "llm_reasoning": reasoning}
        except Exception as exc:  # noqa: BLE001 - any failure keeps the rule risk
            log.warning("Bedrock %s failed: %s", model_id, _error_code(exc))
            if i == 0 and _is_model_access_error(exc):
                continue                    # retry once with the Nova fallback
            return rules_only
    return rules_only


# ----- WARN branch (placeholders) -----
def select_advice(state: FarmRunState) -> dict:
    return {}  # TODO: allowed_advice(farm, crop_stage) -> advice_ids


def compose_message(state: FarmRunState) -> dict:
    return {}  # TODO: build message_hi + message_key_list from strings_hi.json


def guard_check(state: FarmRunState) -> dict:
    return {}  # TODO: chemical words, allowed advice ids, one message per night


def log_decision(state: FarmRunState) -> dict:
    farm = state["farm"]
    message_hi = state.get("message_hi")
    keys = list(state.get("message_key_list", []))
    if not state["weather_available"] and SEND_WHEN_WEATHER_MISSING:
        message_hi, keys = strings.get("fallback_weather"), ["fallback_weather"]

    wants_send = (state["risk"] == "WARN" or not state["weather_available"]) and bool(message_hi)
    send = wants_send and not farm.get("paused", False)
    sent_at = datetime.now(IST).isoformat(timespec="seconds") if send else None

    item = {
        "farm_id": state["farm_id"], "night_date": state["night_date"],
        "forecast_summary": forecast_summary(state["forecast"]) if state.get("forecast") else None,
        "rule_points": state["rule_points"], "rule_score": state["rule_score"],
        "rule_reasons": state["rule_reasons"], "risk": state["risk"],
        "advice_ids": state.get("advice_ids", []), "llm_reasoning": state.get("llm_reasoning"),
        "message_key_list": keys, "message_hi": message_hi,
        "sent": send, "sent_at": sent_at, "audio_key": None,
        "morning_followup": state["risk"] in ("WATCH", "WARN"),
    }
    try:
        get_store().put_run(item, only_if_not_sent=True)
    except AlreadySent:  # another call marked this night as sent first
        return {"send": False, "already_sent": True, "message_hi": message_hi}
    return {"send": send, "sent_at": sent_at, "message_hi": message_hi, "message_key_list": keys,
            "morning_followup": item["morning_followup"]}


# ---------------- routing + graph ----------------
def after_load(state: FarmRunState) -> str:
    return "done" if state["already_sent"] else "go"


def by_risk(state: FarmRunState) -> str:
    return "WARN" if state["risk"] == "WARN" else "OTHER"


def build_graph():
    g = StateGraph(FarmRunState)
    for name, fn in [("load_farm", load_farm), ("fetch_forecast", fetch_forecast),
                     ("rule_risk_score", rule_risk_score), ("llm_assess", llm_assess),
                     ("select_advice", select_advice), ("compose_message", compose_message),
                     ("guard_check", guard_check), ("log_decision", log_decision)]:
        g.add_node(name, fn)
    g.add_edge(START, "load_farm")
    g.add_conditional_edges("load_farm", after_load, {"done": END, "go": "fetch_forecast"})
    g.add_edge("fetch_forecast", "rule_risk_score")
    g.add_edge("rule_risk_score", "llm_assess")
    g.add_conditional_edges("llm_assess", by_risk, {"WARN": "select_advice", "OTHER": "log_decision"})
    g.add_edge("select_advice", "compose_message")
    g.add_edge("compose_message", "guard_check")
    g.add_edge("guard_check", "log_decision")
    g.add_edge("log_decision", END)
    return g.compile()


GRAPH = build_graph()


def run_evening(farm_id: str, night_date: str) -> FarmRunState:
    """Run the graph. Raises FarmNotFound. Returns the final state."""
    state = GRAPH.invoke({"farm_id": farm_id, "night_date": night_date, "started_at": time.monotonic()})
    if state.get("already_sent") and "risk" not in state:
        run = state.get("existing_run") or {}
        state = {**state, **{k: run.get(k) for k in
                 ("risk", "rule_score", "rule_reasons", "llm_reasoning", "advice_ids", "message_hi")}}
        state["advice_ids"] = state.get("advice_ids") or []
        state["rule_reasons"] = state.get("rule_reasons") or []
    state["send"] = bool(state.get("send")) and not state.get("already_sent")
    return state
