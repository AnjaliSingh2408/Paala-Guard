"""Paala Guard agent API (docs/contracts.md §3.3-3.6).

/agent/evening  -> graphs/evening.py (quiet hours hold the send)
/agent/morning  -> graphs/morning.py: 1st ask, 2nd ask (10:00), close as no_reply after that
/agent/onboard  -> every message from a chat, found by chat_id: sign-up (graphs/signup.py) for new chats,
                   the morning reply for known farms
/agent/resume   -> button taps and replies for a known farm_id (flow evening | morning | onboard)

Commands (stop, start, delete) and spray/medicine questions are handled here, in every flow.
Quiet hours (21:00-07:00 IST) apply only to messages the agent starts: evening and morning.
Replies (onboard, resume) are always answered.
"""
import json
import logging
from datetime import date, timedelta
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
from .graphs import morning, signup
from .graphs.evening import FarmNotFound, run_evening
from .graphs.evening import get_checkpointer as evening_checkpointer
from .graphs.evening import thread_id
from .quiet import in_quiet_hours, now_ist
from .store import get_store

_HERE = Path(__file__).resolve()
DEMO_FILES = [_HERE.parents[1] / "shared" / "seed" / "demo.json", _HERE.parents[2] / "shared" / "seed" / "demo.json"]

DATE = r"^\d{4}-\d{2}-\d{2}$|^DEMO_DATE$"

app = FastAPI(title="Paala Guard agent", version="0.2.0")
log = logging.getLogger(__name__)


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


def out_msg(out: dict | None) -> dict | None:
    """A graph's {"text_hi", "button_keys", "actions"} -> the Message object."""
    return msg(out["text_hi"], out.get("button_keys"), out.get("actions")) if out else None


def yesterday_ist() -> str:
    return (now_ist().date() - timedelta(days=1)).isoformat()


def delete_farm(farm: dict) -> None:
    """cmd_delete: Farms, Runs and Feedback items, and the farm's LangGraph threads."""
    farm_id = farm["farm_id"]
    nights = get_store().delete_farm(farm_id)
    morning.delete_threads(farm_id, nights)
    signup.delete_thread(farm_id, farm.get("onboard_date"))
    saver = evening_checkpointer()
    for night in nights if saver else []:
        try:
            saver.delete_thread(thread_id(farm_id, night, "evening"))
        except Exception as exc:  # noqa: BLE001 - checkpoints also expire by TTL (30 days)
            log.warning("could not delete evening thread %s %s: %s", farm_id, night, exc)


def command_reply(farm: dict | None, reply: str) -> dict | None:
    """stop / start / delete / spray question. Returns the Message, or None if the reply is none of these."""
    if is_command(reply, "cmd_delete"):
        if farm:
            delete_farm(farm)
        return msg(strings.get("deleted"))
    if is_command(reply, "cmd_stop"):
        if farm:
            get_store().update_farm(farm["farm_id"], {"paused": True})
        return msg(strings.get("paused"))
    if is_command(reply, "cmd_start") and farm and not farm.get("onboarding"):
        get_store().update_farm(farm["farm_id"], {"paused": False})
        return msg(strings.get("resumed"))
    if mentions_chemicals(reply):
        return msg(strings.get(get_advice("ASK_KVK")["text_key"]))
    return None


def morning_reply(farm_id: str, night: str, reply: str) -> tuple[dict | None, bool]:
    """Feed a reply to the morning thread, starting it first if needed. Returns (Message, done)."""
    st = morning.status(farm_id, night)
    if st["exists"] and not st["waiting"]:   # already answered (or closed): nothing changes
        return msg(strings.get("thanks")), True
    if not st["exists"]:
        morning.start(farm_id, night)
    out, done = morning.resume(farm_id, night, reply)
    return out_msg(out), done


def close_unanswered_morning(farm_id: str, night: str) -> None:
    """Asked twice and still no answer: record no_reply (no offset change)."""
    fb = get_store().get_feedback(farm_id, night) or {}
    st = morning.status(farm_id, night)
    if st["waiting"] and fb.get("asked_count", 0) >= 2 and fb.get("frost_observed") is None:
        morning.close_no_reply(farm_id, night)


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
    """Every inbound message from a chat (text, voice transcript, location). Replies: no quiet hours."""
    store = get_store()
    reply = body.reply.strip()
    farm = store.find_farm_by_chat(body.chat_id)
    base = {"farm_id": farm["farm_id"] if farm else None,
            "night_date": (farm or {}).get("onboard_date") if farm and farm.get("onboarding") else yesterday_ist()}

    cmd = command_reply(farm, reply)
    if cmd:
        return {**base, "done": not (farm and farm.get("onboarding")), "message": cmd}
    if not reply and farm:
        return {**base, "done": False, "message": msg(strings.get("voice_retry"))}

    if not farm:                                 # new chat: start sign-up
        farm_id, onboard_date, out = signup.start(body.chat_id)
        done = False
        if parse_location_reply := signup.parse_location(reply):   # first message was already a location
            out, done = signup.resume(farm_id, onboard_date, reply)
        return {"farm_id": farm_id, "night_date": onboard_date, "done": done, "message": out_msg(out)}

    if farm.get("onboarding"):                   # sign-up in progress
        out, done = signup.resume(farm["farm_id"], farm["onboard_date"], reply)
        return {**base, "done": done, "message": out_msg(out)}

    # A known farm writing in: the answer to this morning's question, if one is open.
    night = yesterday_ist()
    if morning.status(farm["farm_id"], night)["waiting"]:
        message, done = morning_reply(farm["farm_id"], night, reply)
        return {**base, "night_date": night, "done": done, "message": message}
    return {**base, "done": True, "message": msg(strings.get("thanks"))}


@app.post("/agent/evening")
def evening(body: NightIn):
    night, err = resolve_night(body.night_date)
    if err:
        return err
    quiet = in_quiet_hours()
    try:
        st = run_evening(body.farm_id, night, hold_send=quiet)
    except FarmNotFound:
        return error(404, f"unknown farm_id {body.farm_id}")
    try:   # last night's morning question: asked twice, never answered -> no_reply
        close_unanswered_morning(body.farm_id, (date.fromisoformat(night) - timedelta(days=1)).isoformat())
    except Exception as exc:  # noqa: BLE001 - never block tonight's warning
        log.warning("could not close morning thread for %s: %s", body.farm_id, exc)
    message = None
    if st.get("send") and st.get("message_hi"):
        buttons = [] if st.get("message_key_list") == ["fallback_weather"] else ["btn_ack", "btn_more"]
        message = msg(st["message_hi"], buttons, ["ack", "more"][:len(buttons)])
    out = {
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
    if quiet:
        out["held"] = "quiet_hours"
    return out


@app.post("/agent/morning")
def morning_ask(body: NightIn):
    """07:30 first ask, 10:00 second ask (only if no answer yet), any later call closes as no_reply."""
    night, err = resolve_night(body.night_date)
    if err:
        return err
    farm, err = farm_or_404(body.farm_id)
    if err:
        return err
    out = {"farm_id": body.farm_id, "night_date": night, "send": False, "message": None}
    if farm.get("paused") or farm.get("onboarding"):
        return out
    if in_quiet_hours():
        return {**out, "held": "quiet_hours"}

    store = get_store()
    fb = store.get_feedback(body.farm_id, night) or {"farm_id": body.farm_id, "night_date": night, "asked_count": 0}
    st = morning.status(body.farm_id, night)
    if not st["exists"]:
        question = morning.start(body.farm_id, night)
    elif not st["waiting"] or fb.get("frost_observed") is not None:
        return {**out, "asked_count": fb.get("asked_count", 0)}       # answered (fully or partly): no nagging
    elif fb.get("asked_count", 0) < 2:
        question = morning.question(st["pending"] or "frost", farm)    # the second ask
    else:
        morning.close_no_reply(body.farm_id, night)
        return {**out, "asked_count": fb["asked_count"], "closed": "no_reply"}
    fb["asked_count"] = fb.get("asked_count", 0) + 1
    store.put_feedback(fb)
    return {**out, "send": True, "message": out_msg(question), "asked_count": fb["asked_count"]}


@app.post("/agent/resume")
def resume(body: ResumeIn):
    """Button taps and replies. Replies are always answered (no quiet hours)."""
    night, err = resolve_night(body.night_date)
    if err:
        return err
    farm, err = farm_or_404(body.farm_id)
    if err:
        return err
    out = {"farm_id": body.farm_id, "night_date": night, "flow": body.flow, "done": True, "message": None}
    reply = body.reply.strip()
    action = reply.split("|", 1)[0]

    cmd = command_reply(farm, reply)
    if cmd:
        return {**out, "message": cmd}
    if not reply:  # a voice note that could not be transcribed
        return {**out, "done": False, "message": msg(strings.get("voice_retry"))}

    if farm.get("onboarding"):   # sign-up buttons (crop_*, sow_*, irr_*) arrive here as well
        message, done = signup.resume(body.farm_id, farm["onboard_date"], reply)
        return {**out, "flow": "onboard", "night_date": farm["onboard_date"], "done": done, "message": out_msg(message)}
    if body.flow == "morning":
        message, done = morning_reply(body.farm_id, night, reply)
        return {**out, "done": done, "message": message}
    if body.flow == "evening" and action == "more":
        run = get_store().get_run(body.farm_id, night) or {}
        return {**out, "message": msg(run["message_hi"]) if run.get("message_hi") else msg(strings.get("thanks"))}
    return {**out, "message": msg(strings.get("thanks"))}   # ack, or anything else
