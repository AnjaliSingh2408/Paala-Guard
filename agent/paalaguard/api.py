"""Paala Guard agent API (docs/contracts.md §3.3-3.6).

/agent/evening runs the LangGraph evening graph. onboard, morning and resume are still simple mocks.
"""
import json
from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import strings
from .advice import get_advice
from .auth import key_matches
from .guard import is_command, mentions_chemicals
from .graphs.evening import FarmNotFound, run_evening
from .store import get_store

_HERE = Path(__file__).resolve()
DEMO_FILES = [_HERE.parents[1] / "shared" / "seed" / "demo.json", _HERE.parents[2] / "shared" / "seed" / "demo.json"]

DATE = r"^\d{4}-\d{2}-\d{2}$|^DEMO_DATE$"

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
    reply: str = ""


# ---------- helpers ----------
def farm_or_404(farm_id: str):
    farm = get_store().get_farm(farm_id)
    return farm, (None if farm else error(404, f"unknown farm_id {farm_id}"))


def resolve_night(night_date: str):
    """'DEMO_DATE' -> shared/seed/demo.json demo_date. Returns (date, error_response)."""
    if night_date == "DEMO_DATE":
        path = next((p for p in DEMO_FILES if p.exists()), None)
        if not path:
            return None, error(400, "DEMO_DATE is not set (run scripts/find_demo_nights.py --pick)")
        night_date = json.loads(path.read_text(encoding="utf-8"))["demo_date"]
    try:
        date.fromisoformat(night_date)
    except ValueError:
        return None, error(400, f"invalid night_date {night_date}")
    return night_date, None


def farm_name(farm: dict) -> str:
    return farm.get("name") or strings.get("name_fallback")


def msg(text_hi: str, button_keys: list[str] | None = None, actions: list[str] | None = None) -> dict:
    """Message for n8n. Each button has its Hindi label and its callback action, so n8n builds
    callback_data = "<action>|<farm_id>|<night_date>" without knowing what the question was."""
    keys = button_keys or []
    acts = actions or [k.removeprefix("btn_") for k in keys]
    out = Message(text_hi=text_hi, button_keys=keys).model_dump()
    out["buttons"] = [{"key": k, "text_hi": strings.get(k), "action": a} for k, a in zip(keys, acts)]
    return out


# ---------- routes ----------
@app.get("/health")
def health():
    return {"ok": True}


@app.post("/agent/onboard")
def onboard(body: OnboardIn):
    if mentions_chemicals(body.reply):
        return {"farm_id": None, "done": False, "message": msg(strings.get(get_advice("ASK_KVK")["text_key"]))}
    # MOCK: onboarding is not built yet.
    return {"farm_id": None, "done": False, "message": msg(strings.get("onboard_soon"))}


@app.post("/agent/evening")
def evening(body: NightIn):
    night, err = resolve_night(body.night_date)
    if err:
        return err
    try:
        st = run_evening(body.farm_id, night)
    except FarmNotFound:
        return error(404, f"unknown farm_id {body.farm_id}")
    message = None
    if st.get("send") and st.get("message_hi"):
        buttons = [] if st.get("message_key_list") == ["fallback_weather"] else ["btn_ack", "btn_more"]
        message = msg(st["message_hi"], buttons, ["ack", "more"][:len(buttons)])
    return {
        "farm_id": body.farm_id,
        "night_date": night,
        "risk": st.get("risk"),
        "rule_score": st.get("rule_score"),
        "rule_reasons": st.get("rule_reasons", []),
        "llm_reasoning": st.get("llm_reasoning"),
        "advice_ids": st.get("advice_ids", []),
        "send": bool(message),
        "message": message,
    }


@app.post("/agent/morning")
def morning(body: NightIn):
    night, err = resolve_night(body.night_date)
    if err:
        return err
    farm, err = farm_or_404(body.farm_id)
    if err:
        return err
    send = not farm.get("paused", False)
    return {
        "farm_id": body.farm_id,
        "night_date": night,
        "send": send,
        "message": msg(strings.get("q_frost", name=farm_name(farm)), ["btn_yes", "btn_no"],
                       ["frost_yes", "frost_no"]) if send else None,
    }


@app.post("/agent/resume")
def resume(body: ResumeIn):
    night, err = resolve_night(body.night_date)
    if err:
        return err
    farm, err = farm_or_404(body.farm_id)
    if err:
        return err
    out = {"farm_id": body.farm_id, "night_date": night, "flow": body.flow, "done": True, "message": None}
    reply = body.reply.strip()
    action = reply.split("|", 1)[0]

    if not reply:  # a voice note that could not be transcribed
        out.update(done=False, message=msg(strings.get("voice_retry")))
    elif is_command(reply, "cmd_delete"):
        out["message"] = msg(strings.get("deleted"))
    elif is_command(reply, "cmd_stop"):
        out["message"] = msg(strings.get("paused"))
    elif mentions_chemicals(reply):
        out["message"] = msg(strings.get(get_advice("ASK_KVK")["text_key"]))
    elif body.flow == "morning" and action in ("frost_yes", "frost_no"):
        run = get_store().get_run(body.farm_id, night) or {}
        missed = action == "frost_yes" and run.get("risk", "NONE") == "NONE"
        text = strings.get("q_acted")
        if missed:
            text = strings.get("learn_earlier") + "\n" + text
        out.update(done=False, message=msg(text, ["btn_yes", "btn_no"], ["acted_yes", "acted_no"]))
    elif body.flow == "morning" and action in ("acted_yes", "acted_no"):
        out["message"] = msg(strings.get("thanks"))
    elif body.flow == "evening" and action == "more":
        run = get_store().get_run(body.farm_id, night) or {}
        out["message"] = msg(run["message_hi"]) if run.get("message_hi") else msg(strings.get("thanks"))
    else:  # ack, or anything else
        out["message"] = msg(strings.get("thanks"))
    return out
