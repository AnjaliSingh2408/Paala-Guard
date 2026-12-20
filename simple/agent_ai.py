"""The agent's AI steps for the simple version: Bedrock first, Gemini as the fallback, and a record of
which AI did what, for the "How the agent decided" panel.

The agent (agent/paalaguard/graphs/evening.py) already tries BEDROCK_MODEL_ID and then
BEDROCK_FALLBACK_MODEL_ID when Bedrock refuses access. Here the fallback slot is pointed at Gemini
("gemini:<model>") when GEMINI_API_KEY is set, by wrapping the agent's make_llm(). The agent's own code
is not changed, and its limits still hold for any model: the AI may only RAISE the rule risk, and may
only pick advice ids from the farm's allowed, non-chemical list (anything else is dropped).
Only farm facts (crop, stage, rule reasons) are sent; never the farmer's name or email.
"""
import os
import threading

from paalaguard.graphs import evening

import summary

GEMINI_PREFIX = "gemini:"
_trace = threading.local()
_original_make_llm = evening.make_llm


def start_trace() -> None:
    _trace.calls = []


def calls() -> list[dict]:
    """[{"task": "assess" | "advice" | ..., "provider": "Bedrock" | "Gemini", "ok": bool}] since start_trace()."""
    return list(getattr(_trace, "calls", []))


def _record(task: str, provider: str, ok: bool) -> None:
    if not hasattr(_trace, "calls"):
        _trace.calls = []
    _trace.calls.append({"task": task, "provider": provider, "ok": ok})


def _task(messages) -> str:
    system = next((text for role, text in messages if role == "system"), "")
    return system.split(".", 1)[0].removeprefix("TASK=").strip().lower() if system.startswith("TASK=") else "other"


class _Reply:
    def __init__(self, text: str):
        self.content = text


class _GeminiChat:
    def __init__(self, model: str):
        self.model = model

    def invoke(self, messages):
        system = next((t for r, t in messages if r == "system"), "")
        human = next((t for r, t in messages if r == "human"), "")
        return _Reply(summary.gemini(self.model, system, human))


class _Logged:
    def __init__(self, inner, provider: str):
        self.inner, self.provider = inner, provider

    def invoke(self, messages):
        task = _task(messages)
        try:
            out = self.inner.invoke(messages)
        except Exception:
            _record(task, self.provider, False)
            raise
        _record(task, self.provider, True)
        return out


def make_llm(model_id: str, timeout_s: float):
    if model_id.startswith(GEMINI_PREFIX):
        return _Logged(_GeminiChat(model_id[len(GEMINI_PREFIX):]), "Gemini")
    return _Logged(_original_make_llm(model_id, timeout_s), "Bedrock")


def install() -> None:
    """Wrap the agent's LLM factory, and use Gemini as its fallback model when a Gemini key is set."""
    evening.make_llm = make_llm
    if os.getenv("GEMINI_API_KEY") and not os.getenv("BEDROCK_FALLBACK_MODEL_ID"):
        os.environ["BEDROCK_FALLBACK_MODEL_ID"] = GEMINI_PREFIX + os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")


def provider_for(task: str) -> str | None:
    """The AI that answered this task in the current check, or None (no AI answered: the rules decided)."""
    for c in reversed(calls()):
        if c["task"] == task and c["ok"]:
            return c["provider"]
    return None
