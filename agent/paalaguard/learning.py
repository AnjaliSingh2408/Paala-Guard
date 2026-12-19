"""Per-farm learning: the farm offset (docs/contracts.md §1.1, §1.3).

Rules, applied once per farm and night after the morning answer:
1. Frost observed on a WATCH or NONE night -> offset +1, and the farmer hears "learn_earlier".
2. Three WARN nights in a row (consecutive dates), each with frost_observed = false -> offset -1.
   For crops with sensitivity 1.0 the offset never goes below 0 (a fully sensitive crop is never
   made "safer" than the rules). Nights already used for a -1 do not count again.
3. No reply after the second ask -> record no_reply, no change.
4. The offset is always clamped to -2..+2.
Anything else (frost on a WARN night, no frost on a NONE night, unclear answer) -> no change.
"""
from datetime import date, timedelta

OFFSET_MIN, OFFSET_MAX = -2, 2
WARN_STREAK = 3


def clamp(value: float) -> int:
    return int(max(OFFSET_MIN, min(OFFSET_MAX, round(value))))


def _consecutive(nights: list[str]) -> bool:
    days = [date.fromisoformat(n) for n in nights]
    return all(a - b == timedelta(days=1) for a, b in zip(days, days[1:]))


def decide(*, risk: str | None, sensitivity: float | None, offset: float, feedback: dict,
           history: list[dict] | None = None) -> dict:
    """Work out the offset change for one night.

    risk, sensitivity: from that night's Run. feedback: that night's Feedback item.
    history: the farm's earlier nights, newest first, each {"night_date", "risk", "feedback"}.
    Returns {"change", "offset_after", "reason", "learn_earlier"}.
    """
    old = clamp(offset or 0)
    result = {"change": 0, "offset_after": old, "reason": "no change", "learn_earlier": False}

    if feedback.get("no_reply"):
        result["reason"] = "no reply"
        return result
    frost = feedback.get("frost_observed")
    if frost is None:
        result["reason"] = "frost not answered"
        return result

    if frost is True and risk in ("NONE", "WATCH"):
        new = clamp(old + 1)
        result.update(change=new - old, offset_after=new, learn_earlier=True,
                      reason=f"frost on a {risk} night")
        if new == old:
            result["reason"] += " (offset already at +2)"
        return result

    if frost is False and risk == "WARN":
        streak = [feedback.get("night_date")] + [h["night_date"] for h in (history or [])[:WARN_STREAK - 1]]
        earlier = (history or [])[:WARN_STREAK - 1]
        if len(earlier) < WARN_STREAK - 1 or not all(streak) or not _consecutive(streak):
            result["reason"] = "WARN without frost (streak too short)"
            return result
        for h in earlier:
            fb = h.get("feedback") or {}
            if h.get("risk") != "WARN" or fb.get("frost_observed") is not False or fb.get("offset_change"):
                result["reason"] = "WARN without frost (streak broken)"
                return result
        new = clamp(old - 1)
        if (sensitivity or 0) >= 1.0:
            new = max(new, min(old, 0))   # never below 0 for sensitivity 1.0 (and never raised by this rule)
        result.update(change=new - old, offset_after=new, reason=f"{WARN_STREAK} WARN nights without frost")
        if new == old:
            result["reason"] += " (kept: sensitivity 1.0 crop at offset 0)" if (sensitivity or 0) >= 1.0 \
                else " (offset already at -2)"
        return result

    return result
