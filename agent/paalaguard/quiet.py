"""Quiet hours: 21:00-07:00 IST. They apply ONLY to messages the agent starts (evening warning,
morning question). Replies to a farmer's own message are always sent."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
QUIET_START, QUIET_END = time(21, 0), time(7, 0)


def now_ist() -> datetime:
    """Separate function so tests can fix the clock."""
    return datetime.now(IST)


def in_quiet_hours(at: datetime | None = None) -> bool:
    t = (at or now_ist()).astimezone(IST).time()
    return t >= QUIET_START or t < QUIET_END
