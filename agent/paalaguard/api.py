"""Paala Guard agent API (docs/contracts.md §3.3-3.6). MOCK responses for now."""
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import strings
from .advice import get_advice
from .auth import key_matches

SEED_FARMS = Path(__file__).resolve().parents[1] / "shared" / "seed" / "farms.json"
if not SEED_FARMS.exists():  # repo layout: <repo>/agent/paalaguard -> <repo>/shared
    SEED_FARMS = Path(__file__).resolve().parents[2] / "shared" / "seed" / "farms.json"

DATE = r"^\d{4}-\d{2}-\d{2}$|^DEMO_DATE$"

# Deterministic mock results (replaced by the LangGraph agent later).
MOCK_EVENING = {
    "F-AGR-001": {"risk": "WARN", "rule_score": 10.0, "min_temp": 2,
                  "rule_reasons": ["min 2C", "clear sky", "calm wind"],
                  "advice_ids": ["IRR_EVENING", "SMOKE_NW"]},
    "F-HIS-002": {"risk": "WARN", "rule_score": 8.0, "min_temp": 3,
                  "rule_reasons": ["min 3C", "clear sky", "calm wind", "small dew gap"],
                  "advice_ids": ["SMOKE_NW", "COVER_YOUNG"]},
    "F-BAT-003": {"risk": "NONE", "rule_score": 3.0, "min_temp": 2,
                  "rule_reasons": ["min 2C", "clear sky", "calm wind"],
                  "advice_ids": []},
}
DEFAULT_MOCK = {"risk": "NONE", "rule_score": 0.0, "min_temp": None, "rule_reasons": [], "advice_ids": []}
MOCK_REASONING = "MOCK: fixed response, no weather or LLM call."

app = FastAPI(title="Paala Guard agent", version="0.1.0")


# ---------- errors: {"error": "...", "fallback": false} ----------
def error(status: int, message: str, fallback: bool = False) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message, "fallback": fallback})


@app.exception_handler(RequestValidationError)
async def bad_request(_: Request, exc: RequestValidationError):
    first = exc.errors()[0] if exc.errors() else {}
    where = ".".join(str(p) for p in first.get("loc", []) if p != "body")
    return error(400, f"invalid input: {where} {first.get('msg', '')}".strip())


@app.middleware("http")
async def require_internal_key(request: Request, call_next):
    if request.url.path.startswith("/agent/"):
        try:
            ok = key_matches(request.headers.get("x-internal-key"))
        except Exception:  # Secrets Manager unreachable
            return error(503, "auth unavailable")
        if not ok:
            return error(401, "missing or wrong X-Internal-Key")
    return await call_next(request)


# ---------- models ----------
class Message(BaseModel):
    text_hi: str
    button_keys: list[str]


class OnboardIn(BaseModel):
    chat_id: int
    reply: str = ""


class NightIn(BaseModel):
    farm_id: str = Field(max_length=40)
    night_date: str = Field(pattern=DATE)


class ResumeIn(NightIn):
    flow: Literal["onboard", "evening", "morning"]
    reply: str


# ---------- helpers ----------
@lru_cache(maxsize=1)
def seed_farms() -> dict:
    return {f["farm_id"]: f for f in json.loads(SEED_FARMS.read_text(encoding="utf-8"))}


def farm_or_404(farm_id: str):
    farm = seed_farms().get(farm_id)
    return farm, (None if farm else error(404, f"unknown farm_id {farm_id}"))


def farm_name(farm: dict) -> str:
    return farm.get("name") or strings.get("name_fallback")


def tokens(text: str) -> str:
    """Lower-case, punctuation -> spaces, padded, for whole-word / whole-phrase matching."""
    return " " + " ".join(re.split(r"[\s,.!?।|]+", text.lower())).strip() + " "


def mentions_chemicals(text: str) -> bool:
    t = tokens(text)
    return any(f" {w.lower()} " in t for w in strings.get_list("chemical_words"))


def is_command(text: str, key: str) -> bool:
    t = text.strip().lower()
    return any(t == w.lower() for w in strings.get_list(key))


def warning_text(farm: dict, mock: dict) -> str:
    lines = [strings.get("forecast_prefix"),
             strings.get("warn_intro", name=farm_name(farm), min_temp=mock["min_temp"])]
    lines += [strings.get(get_advice(a)["text_key"]) for a in mock["advice_ids"]]
    return "\n".join(lines)


def msg(text_hi: str, button_keys: list[str] | None = None) -> dict:
    return Message(text_hi=text_hi, button_keys=button_keys or []).model_dump()


# ---------- routes ----------
@app.get("/health")
def health():
    return {"ok": True}


@app.post("/agent/onboard")
def onboard(body: OnboardIn):
    # MOCK: onboarding is not built yet.
    return {"farm_id": None, "done": False, "message": msg(strings.get("onboard_soon"))}


@app.post("/agent/evening")
def evening(body: NightIn):
    farm, err = farm_or_404(body.farm_id)
    if err:
        return err
    mock = MOCK_EVENING.get(body.farm_id, DEFAULT_MOCK)
    send = mock["risk"] == "WARN" and not farm.get("paused", False)
    return {
        "farm_id": body.farm_id,
        "night_date": body.night_date,
        "risk": mock["risk"],
        "rule_score": mock["rule_score"],
        "rule_reasons": mock["rule_reasons"],
        "llm_reasoning": MOCK_REASONING,
        "advice_ids": mock["advice_ids"],
        "send": send,
        "message": msg(warning_text(farm, mock), ["btn_ack", "btn_more"]) if send else None,
    }


@app.post("/agent/morning")
def morning(body: NightIn):
    farm, err = farm_or_404(body.farm_id)
    if err:
        return err
    send = not farm.get("paused", False)
    return {
        "farm_id": body.farm_id,
        "night_date": body.night_date,
        "send": send,
        "message": msg(strings.get("q_frost", name=farm_name(farm)), ["btn_yes", "btn_no"]) if send else None,
    }


@app.post("/agent/resume")
def resume(body: ResumeIn):
    farm, err = farm_or_404(body.farm_id)
    if err:
        return err
    out = {"farm_id": body.farm_id, "night_date": body.night_date, "flow": body.flow, "done": True, "message": None}
    reply = body.reply.strip()
    action = reply.split("|", 1)[0]

    if is_command(reply, "cmd_delete"):
        out["message"] = msg(strings.get("deleted"))
    elif is_command(reply, "cmd_stop"):
        out["message"] = msg(strings.get("paused"))
    elif mentions_chemicals(reply):
        out["message"] = msg(strings.get(get_advice("ASK_KVK")["text_key"]))
    elif body.flow == "morning" and action in ("frost_yes", "frost_no"):
        missed = action == "frost_yes" and MOCK_EVENING.get(body.farm_id, DEFAULT_MOCK)["risk"] == "NONE"
        text = strings.get("q_acted")
        if missed:
            text = strings.get("learn_earlier") + "\n" + text
        out.update(done=False, message=msg(text, ["btn_yes", "btn_no"]))
    elif body.flow == "morning" and action in ("acted_yes", "acted_no"):
        out["message"] = msg(strings.get("thanks"))
    elif body.flow == "evening" and action == "more":
        mock = MOCK_EVENING.get(body.farm_id, DEFAULT_MOCK)
        out["message"] = msg(warning_text(farm, mock)) if mock["advice_ids"] else msg(strings.get("thanks"))
    else:  # ack, or anything else
        out["message"] = msg(strings.get("thanks"))
    return out
