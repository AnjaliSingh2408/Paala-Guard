"""Tonight's warning and a short summary, in the farmer's language.

warning_text(): the fixed warning sentences (Hindi: the agent's own checked message_hi).
summary(): an AI summary written ONLY from the night's facts and the advice the agent already chose.
Providers, in order: Amazon Bedrock (BEDROCK_MODEL_ID), then Google Gemini as a fallback (GEMINI_API_KEY),
then the fixed template summary. Every AI text must pass the same chemical-word and dose checks (and
Bedrock Guardrails when GUARDRAIL_ID is set). The farmer's name and email are never sent to any model:
the model writes the word FARMER and the name is put in afterwards.
"""
import json
import logging
import os
import re

import i18n
import boto3
import requests
from botocore.config import Config

from paalaguard.advice import get_advice
from paalaguard.guard import apply_guardrail, tokens

log = logging.getLogger(__name__)
BEDROCK_TIMEOUT_S = 8
GEMINI_TIMEOUT_S = 10
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
NAME_TOKEN = "FARMER"
MAX_LEN = 700
DOSE_RE = re.compile(r"\d+(?:[.,]\d+)?\s*(?:ml|mg|gm|g|kg|l|litre|liter|litres|liters)\b", re.IGNORECASE)
LATIN = re.compile(r"^[a-z /]+$")

SYSTEM = (
    "You write a short frost summary for ONE farmer in India. Write it in {language}, in simple everyday words. "
    "Use ONLY the facts given. 2 or 3 short sentences, plain text, no lists, no markdown. "
    "Say clearly whether frost is likely tonight, and the lowest temperature. "
    "If protection steps are given, mention only those steps. Never add any other advice. "
    "Never mention chemicals, sprays, medicines, pesticides, fertilisers or doses. "
    "Start by addressing the farmer with the exact word FARMER (it is replaced by their name later). "
    "Answer with ONLY JSON: {{\"summary\": \"...\"}}"
)


def min_temp(state: dict, run: dict | None) -> int | None:
    forecast = state.get("forecast")
    if forecast and forecast.get("temperature_2m"):
        return round(min(forecast["temperature_2m"])) + 0          # same rounding as the agent
    fs = (run or {}).get("forecast_summary") or {}
    return round(fs["min_temp_c"]) + 0 if fs.get("min_temp_c") is not None else None


def warning_text(lang: str, run: dict | None, name: str, temp: int | None) -> str | None:
    """The night's warning sentences, or None when the agent sent no warning."""
    if not run or not run.get("message_hi"):
        return None
    if lang == "hi":
        return run["message_hi"]
    keys = run.get("message_key_list") or []
    if keys == ["fallback_weather"]:
        return i18n.t(lang, "fallback_weather")
    parts, i = [], 0
    while i < len(keys):
        key = keys[i]
        if key == "forecast_prefix" and i + 1 < len(keys) and keys[i + 1] == "warn_intro":
            parts.append(i18n.t(lang, "forecast_prefix") + " " + i18n.t(lang, "warn_intro", name=name, min_temp=temp))
            i += 2
            continue
        parts.append(i18n.t(lang, key))
        i += 1
    return "\n".join(parts)


def advice_texts(lang: str, run: dict | None) -> list[str]:
    return [i18n.t(lang, get_advice(a)["text_key"]) for a in (run or {}).get("advice_ids") or []]


def template_summary(lang: str, risk: str, name: str, temp: int | None, weather_ok: bool, run: dict | None) -> str:
    if not weather_ok or temp is None:
        return i18n.t(lang, "sum_noweather")
    key = {"WARN": "sum_warn", "WATCH": "sum_watch"}.get(risk, "sum_none")
    text = i18n.t(lang, key, name=name, min_temp=temp)
    steps = advice_texts(lang, run) if risk == "WARN" else []
    return text + (" " + i18n.t(lang, "sum_advice") + " " + " ".join(steps) if steps else "")


def is_safe(text: str) -> tuple[bool, str]:
    if not text or len(text) > MAX_LEN:
        return False, "empty or too long"
    low, toks = text.lower(), tokens(text)
    for word in i18n.chemical_words():
        w = word.lower()
        hit = f" {w} " in toks if LATIN.match(w) else w in low      # Indic words: also inside longer words
        if hit:
            return False, "chemical word"
    if DOSE_RE.search(text):
        return False, "dose"
    try:
        ok, note = apply_guardrail(text)
    except Exception as exc:  # noqa: BLE001 - guardrail errors mean "not checked": do not show AI text
        return False, f"guardrail error {type(exc).__name__}"
    return ok, note


def converse(model: str, system: str, user: str) -> str:
    """One Bedrock Converse call with boto3 (region from AWS_REGION in simple/.env). Returns the reply text."""
    client = boto3.client("bedrock-runtime", region_name=os.getenv("AWS_REGION", "ap-southeast-2"),
                          config=Config(connect_timeout=2, read_timeout=BEDROCK_TIMEOUT_S,
                                        retries={"total_max_attempts": 1}))
    response = client.converse(
        modelId=model,
        system=[{"text": system}],
        messages=[{"role": "user", "content": [{"text": user}]}],
        inferenceConfig={"maxTokens": 300, "temperature": 0.3},
    )
    return response["output"]["message"]["content"][0]["text"]


def gemini(model: str, system: str, user: str) -> str:
    """One Gemini generateContent call over HTTPS (key from GEMINI_API_KEY in simple/.env). Returns the reply text."""
    resp = requests.post(
        GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip(), "Content-Type": "application/json"},
        json={"systemInstruction": {"parts": [{"text": system}]},
              "contents": [{"role": "user", "parts": [{"text": user}]}],
              "generationConfig": {"temperature": 0.3, "maxOutputTokens": 400,
                                   "responseMimeType": "application/json"}},
        timeout=GEMINI_TIMEOUT_S)
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:200]}")
    return "".join(p.get("text", "") for p in resp.json()["candidates"][0]["content"]["parts"])


def providers() -> list[tuple[str, callable, str]]:
    """[(label, call, model)] in the order they are tried."""
    out = []
    if os.getenv("BEDROCK_MODEL_ID"):
        out.append(("Bedrock", converse, os.environ["BEDROCK_MODEL_ID"]))
    if os.getenv("GEMINI_API_KEY"):
        out.append(("Gemini", gemini, os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")))
    return out


def ai_summary(lang: str, facts: dict, name: str) -> tuple[str, str] | None:
    """(text, provider label) from the first provider whose answer passes the safety checks, else None."""
    system, user = SYSTEM.format(language=i18n.LLM_NAME[lang]), json.dumps(facts, ensure_ascii=False)
    for label, call, model in providers():
        try:
            text = call(model, system, user)
            match = re.search(r"\{.*\}", text, re.DOTALL)
            summary = json.loads(match.group(0))["summary"].strip() if match else ""
        except Exception as exc:  # noqa: BLE001 - try the next provider, then the fixed summary
            log.warning("AI summary via %s failed: %s: %s", label, type(exc).__name__, str(exc)[:300])
            continue
        ok, note = is_safe(summary)
        if not ok:
            log.warning("AI summary via %s rejected: %s", label, note)
            continue
        return summary.replace(NAME_TOKEN, name), label
    return None


def summary(lang: str, risk: str, name: str, temp: int | None, weather_ok: bool, run: dict | None,
            reasons: list[str]) -> dict:
    """{"text": ..., "ai": bool, "source": "Bedrock" | "Gemini" | None}"""
    if weather_ok and temp is not None:
        facts = {"risk_tonight": risk,
                 "meaning": {"WARN": "frost likely", "WATCH": "cold, frost not expected",
                             "NONE": "no frost danger"}.get(risk, "no frost danger"),
                 "lowest_temperature_c": temp, "reasons": reasons,
                 "protection_steps": advice_texts("en", run) if risk == "WARN" else []}
        got = ai_summary(lang, facts, name)
        if got:
            return {"text": got[0], "ai": True, "source": got[1]}
    return {"text": template_summary(lang, risk, name, temp, weather_ok, run), "ai": False, "source": None}
