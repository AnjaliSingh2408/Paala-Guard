"""Safety checks shared by the API and the evening graph.

- mentions_chemicals(): whole-word match against strings_hi.json "chemical_words"
- is_command(): whole-message match against cmd_stop / cmd_delete
- code_check(): a warning may contain ONLY the chosen fixed strings, in some order
- apply_guardrail(): Amazon Bedrock Guardrails ApplyGuardrail on the outgoing text
"""
import logging
import os
import re
from itertools import permutations

from . import strings

log = logging.getLogger(__name__)
REGION = os.environ.get("AWS_REGION", "us-east-1")
JOINS = ("\n", " ")


def tokens(text: str) -> str:
    """Lower-case, punctuation -> spaces, padded, for whole-word / whole-phrase matching."""
    return " " + " ".join(re.split(r"[\s,.!?।|]+", text.lower())).strip() + " "


def mentions_chemicals(text: str) -> bool:
    t = tokens(text)
    return any(f" {w.lower()} " in t for w in strings.get_list("chemical_words"))


def is_command(text: str, key: str) -> bool:
    t = text.strip().lower()
    return any(t == w.lower() for w in strings.get_list(key))


def allowed_messages(segments: list[str]) -> set[str]:
    """Every message that uses exactly these segments, in any order, with an allowed join."""
    return {j.join(p) for p in permutations(segments) for j in JOINS}


def code_check(message: str, segments: list[str]) -> tuple[bool, str]:
    if not message:
        return False, "empty message"
    if mentions_chemicals(message):
        return False, "chemical word"
    if message not in allowed_messages(segments):
        return False, "text not from the chosen strings"
    return True, "ok"


def make_guardrail_client(timeout_s: float):
    """Separate function so tests can replace it."""
    import boto3
    from botocore.config import Config
    cfg = Config(connect_timeout=1, read_timeout=timeout_s, retries={"total_max_attempts": 1})
    return boto3.client("bedrock-runtime", region_name=REGION, config=cfg)


def apply_guardrail(text: str, timeout_s: float = 3.0) -> tuple[bool, str]:
    """(passed, note). No GUARDRAIL_ID configured -> skipped (passed). Errors raise."""
    gid, version = os.environ.get("GUARDRAIL_ID"), os.environ.get("GUARDRAIL_VERSION", "DRAFT")
    if not gid:
        return True, "guardrail not configured"
    resp = make_guardrail_client(timeout_s).apply_guardrail(
        guardrailIdentifier=gid, guardrailVersion=version, source="OUTPUT",
        content=[{"text": {"text": text}}])
    if resp.get("action") == "GUARDRAIL_INTERVENED":
        return False, "guardrail intervened"
    return True, "guardrail passed"
