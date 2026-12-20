"""Page, email and warning text in the farmer's language.

Hindi: shared/strings_hi.json (agent keys, plus page text in its "_simple" section).
Other languages: shared/strings_<lang>.json, with the same keys. Code uses keys only.
A key missing in a language falls back to English.
"""
import json
import re
import string
from functools import lru_cache
from pathlib import Path

SHARED = Path(__file__).resolve().parents[1] / "shared"
LANGS = ["en", "hi", "bn", "pa", "ta", "gu"]
DEFAULT = "en"
SPEECH = {"en": "en-IN", "hi": "hi-IN", "bn": "bn-IN", "pa": "pa-IN", "ta": "ta-IN", "gu": "gu-IN"}
LLM_NAME = {"en": "English", "hi": "Hindi", "bn": "Bengali", "pa": "Punjabi (Gurmukhi script)",
            "ta": "Tamil", "gu": "Gujarati"}


def valid(lang: str | None) -> str:
    return lang if lang in LANGS else DEFAULT


@lru_cache(maxsize=None)
def table(lang: str) -> dict:
    if lang == "hi":
        data = json.loads((SHARED / "strings_hi.json").read_text(encoding="utf-8"))
        flat = {k: v for k, v in data.items() if not k.startswith("_")}
        return {**flat, **data.get("_simple", {})}
    return json.loads((SHARED / f"strings_{lang}.json").read_text(encoding="utf-8"))


def t(lang: str, key: str, **values) -> str:
    text = table(valid(lang)).get(key)
    if text is None:
        text = table(DEFAULT)[key]
    return text.format(**values) if values else text


def names() -> list[tuple[str, str]]:
    """[(code, own name)] for the language picker."""
    return [(code, table(code)["lang_name"]) for code in LANGS]


def chemical_words() -> list[str]:
    """Every language's list, for checking AI text in any language."""
    words = []
    for code in LANGS:
        words += table(code).get("chemical_words", [])
    return words


REASON_RE = {"min": re.compile(r"^min (-?\d+)C$"), "soil": re.compile(r"^soil (-?\d+)C$")}
REASON_KEYS = {"clear sky": "reason_clear", "calm wind": "reason_calm", "small dew gap": "reason_dew",
               "weather unavailable": "reason_noweather"}


def reason(lang: str, code: str) -> str:
    """The agent's rule_reasons ("min 1C", "clear sky", ...) in the farmer's language."""
    for kind, rx in REASON_RE.items():
        m = rx.match(code)
        if m:
            return t(lang, f"reason_{kind}", t=m.group(1))
    key = REASON_KEYS.get(code)
    return t(lang, key) if key else code


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}
