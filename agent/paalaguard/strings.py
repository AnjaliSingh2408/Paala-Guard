"""All user-facing Hindi lives in shared/strings_hi.json. Code uses keys only."""
import json
import os
import string
from functools import lru_cache
from pathlib import Path

# Repo layout: <repo>/agent/paalaguard/strings.py -> <repo>/shared/strings_hi.json.
# In a Lambda image, copy the file next to the package and set STRINGS_PATH.
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "shared" / "strings_hi.json"


@lru_cache(maxsize=1)
def load_strings() -> dict:
    path = Path(os.environ.get("STRINGS_PATH", DEFAULT_PATH))
    return json.loads(path.read_text(encoding="utf-8"))


def keys() -> list[str]:
    """All real string keys (excludes '_romanised' and other '_' sections)."""
    return [k for k in load_strings() if not k.startswith("_")]


def placeholders(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def get(key: str, **values) -> str:
    """Hindi text for key, with {placeholders} filled. Raises KeyError if key or a value is missing."""
    text = load_strings()[key]
    if not isinstance(text, str):
        raise TypeError(f"{key} is a list; use get_list()")
    return text.format(**values)


def get_list(key: str) -> list[str]:
    value = load_strings()[key]
    if not isinstance(value, list):
        raise TypeError(f"{key} is not a list")
    return value


def romanised(key: str, **values):
    """Romanised copy for reviewers who do not read Devanagari."""
    value = load_strings()["_romanised"][key]
    return value.format(**values) if isinstance(value, str) else value
