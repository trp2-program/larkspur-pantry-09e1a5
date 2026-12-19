"""Exact arithmetic and matching a decision module can rely on. Amounts are whole cents."""

import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def usd(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def days_between(start: str, end: str) -> int:
    """Whole calendar days from start to end; the start day is day 0."""
    return (date.fromisoformat(end[:10]) - date.fromisoformat(start[:10])).days


def moment(when: str, tz: str = "UTC") -> datetime:
    """A time that compares safely with any other moment; tz is the zone of a text without an offset."""
    found = datetime.fromisoformat(when.replace("Z", "+00:00"))
    return found if found.tzinfo else found.replace(tzinfo=ZoneInfo(tz))


def next_weekly(slot: str, tz: str, after: datetime) -> datetime:
    """The next time a weekly slot such as "sun 18:00", in time zone tz, comes round at or after a moment."""
    day, _, clock = slot.strip().lower().partition(" ")
    hour, minute = (int(n) for n in (clock or "00:00").split(":")[:2])
    local = after.astimezone(ZoneInfo(tz))
    days = (DAYS.index(day[:3]) - local.weekday()) % 7
    found = (local + timedelta(days=days)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return found if found >= local else found + timedelta(days=7)


def flat(answer: dict) -> dict:
    """An answer whose record may sit inside one key, {"order": {...}}, with the record's fields on top."""
    inner = [v for v in answer.values() if isinstance(v, dict)]
    return {**inner[0], **answer} if len(inner) == 1 else dict(answer)


def find(name: str, *answers):
    """The first value called name at any depth; subscription_id also finds subscription: {"id": ...}."""
    short = name.removesuffix("_id")
    for answer in answers:
        if isinstance(answer, dict):
            if answer.get(name) not in (None, ""):
                return answer[name]
            inside = answer.get(short)
            if short != name and isinstance(inside, str) and inside:
                return inside
            if short != name and isinstance(inside, dict) and inside.get("id"):
                return inside["id"]
        nested = answer.values() if isinstance(answer, dict) else answer if isinstance(answer, list) else ()
        if (found := find(name, *nested)) is not None:
            return found
    return None


def share(amount: int, part: int, total: int) -> int:
    """amount × part ÷ total, rounded half up to the cent."""
    return (2 * amount * part + total) // (2 * total)


def percent(amount: int, pct: int) -> int:
    """pct percent of amount, rounded half up to the cent."""
    return share(amount, pct, 100)


def best_match(wanted: list[str], names: list[str]) -> int | None:
    """Index of the one name the customer's words fit best; None when nothing or several fit equally."""
    said = {w for text in wanted for w in _words(text)}
    scores = [len(said & _words(name)) / max(len(_words(name)), 1) for name in names]
    top = max(scores, default=0)
    return scores.index(top) if top > 0 and scores.count(top) == 1 else None


def _words(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2}
