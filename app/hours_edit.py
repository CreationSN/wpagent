"""/hours: change opening hours day by day.

The user sends only what changes, e.g. "Wednesday: Closed" or "Fri 11-24". We split the
current list into single days, apply the changes, and group equal days again:

    Tuesday – Thursday: 11:00 – 22:00  +  "Wednesday: Closed"
    ->  Tuesday: 11:00 – 22:00 / Wednesday: Closed / Thursday: 11:00 – 22:00

Simple rules run first. Only if they fail does the local model rewrite the sentence into
"day + hours" pairs, and those pass through the same strict checks.
"""
import json
import logging
import re

import httpx

from .config import settings

log = logging.getLogger("hours")

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DASH = "–"   # the site uses an en dash: "11:00 – 22:00"

DAY_RE = re.compile(
    r"\b(?:(mon)(?:day)?|(tue)(?:s|sday)?|(wed)(?:s|nesday)?|(thu)(?:r|rs|rsday)?|(fri)(?:day)?"
    r"|(sat)(?:urday)?|(sun)(?:day)?)s?\b"
    r"|\b(weekdays?|weekends?|every ?day|daily|all week|all days)\b", re.I)
RANGE_WORD = re.compile(r"^\s*(?:-|–|—|to|through|thru|till|until)\s*$", re.I)
TIME = r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?|(midnight|noon)"
HOURS_RE = re.compile(rf"^\s*(?:from\s+)?(?:{TIME})\s*(?:-|–|—|to|until|till)\s*(?:{TIME})\s*$", re.I)

USAGE = (
    "Send only the days that change, one per line. Examples:\n"
    "Wednesday: Closed\n"
    "Friday: 11:00 – 24:00\n"
    "Monday – Friday: 10-22\n"
    "Weekend: 12:00 – 20:00\n"
    "Sunday 11am - 6pm"
)


class HoursError(Exception):
    """The request is unclear; the message tells the user what to send instead."""


# ------------------------------------------------------------------ parsing
def parse_days(spec: str) -> list[int] | None:
    """"Tue – Thu" -> [1, 2, 3]; "weekend" -> [5, 6]; "Sat and Sun" -> [5, 6]."""
    matches = list(DAY_RE.finditer(spec))
    if not matches:
        return None
    days: set[int] = set()
    i = 0
    while i < len(matches):
        m = matches[i]
        group = (m.group(8) or "").lower()
        if group:
            if group.startswith("weekday"):
                days.update(range(0, 5))
            elif group.startswith("weekend"):
                days.update((5, 6))
            else:
                days.update(range(7))
            i += 1
            continue
        first = next(n for n in range(7) if m.group(n + 1))
        nxt = matches[i + 1] if i + 1 < len(matches) else None
        if nxt and not nxt.group(8) and RANGE_WORD.match(spec[m.end():nxt.start()]):
            last = next(n for n in range(7) if nxt.group(n + 1))
            d = first
            while True:            # also works across Sunday, e.g. "Fri – Mon"
                days.add(d)
                if d == last:
                    break
                d = (d + 1) % 7
            i += 2
        else:
            days.add(first)
            i += 1
    return sorted(days)


def _time(hour: str | None, minute: str | None, ampm: str | None, word: str | None) -> str | None:
    if word:
        return "24:00" if word.lower() == "midnight" else "12:00"
    h, mnt = int(hour), int(minute or 0)
    if ampm:
        if not 1 <= h <= 12:
            return None
        pm = ampm.lower().startswith("p")
        h = (h % 12) + (12 if pm else 0)
    if not (0 <= h <= 24 and 0 <= mnt <= 59) or (h == 24 and mnt):
        return None
    return f"{h:02d}:{mnt:02d}"


def parse_hours(value: str) -> str | None:
    """"11-22" -> "11:00 – 22:00"; "closed" -> "Closed"; nonsense -> None."""
    v = value.strip().strip(".").strip()
    if re.fullmatch(r"(?:we\s+are\s+|is\s+|are\s+)?closed(?:\s+all\s+day)?", v, re.I):
        return "Closed"
    m = HOURS_RE.match(v)
    if not m:
        return None
    start, end = _time(*m.group(1, 2, 3, 4)), _time(*m.group(5, 6, 7, 8))
    if not start or not end or start == end:
        return None
    return f"{start} {DASH} {end}"


def parse_line(line: str) -> tuple[list[int], str] | None:
    """"Wednesday: Closed" / "Mon - Fri 10-22" -> (days, hours)."""
    m = re.search(r"\d|closed|midnight|noon", line, re.I)
    if not m:
        return None
    days = parse_days(line[:m.start()])
    hours = parse_hours(line[m.start():])
    return (days, hours) if days and hours else None


def _ask_model(text: str, current: list[str], allow_none: bool = True) -> list[dict]:
    """allow_none=True (the refusal fix): the model is told to return no changes when unsure."""
    schema = {"type": "object", "properties": {"changes": {"type": "array", "items": {
        "type": "object", "properties": {"days": {"type": "string"}, "hours": {"type": "string"}},
        "required": ["days", "hours"]}}}, "required": ["changes"]}
    system = ("You turn a restaurant opening-hours request into JSON changes. "
              "days: English day names or a range like 'Monday - Friday'. "
              "hours: 'HH:MM - HH:MM' (24-hour clock) or 'Closed'. "
              "Only include the days the user wants to change. Reply with JSON only.")
    if allow_none:
        system += (" If the request does not clearly say which days change and what the new hours are, "
                   "return an empty changes list. Never guess.")
    user = "Current opening hours:\n" + "\n".join(current) + f"\n\nRequest: {text[:500]}"
    try:
        r = httpx.post(f"{settings.ollama_base_url}/api/chat", timeout=90, json={
            "model": settings.ollama_chat_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False, "format": schema, "options": {"temperature": 0, "num_ctx": 2048},
        })
        r.raise_for_status()
        data = json.loads(r.json()["message"]["content"])
        return [c for c in data.get("changes", []) if isinstance(c, dict)]
    except Exception as e:  # noqa: BLE001
        log.warning("Model could not parse hours request: %s", e)
        return []


def parse_request(text: str, current: list[str], use_model: bool = True,
                  refuse_unclear: bool = True) -> list[tuple[list[int], str]]:
    """refuse_unclear=True is the refusal fix: the model is asked only when a day is named, and it
    may return no changes. False = the first version (paper)."""
    lines = [ln for ln in re.split(r"[\n;]+", text) if ln.strip()]
    if not lines:
        raise HoursError(USAGE)
    changes = [parse_line(ln) for ln in lines]
    if all(changes):
        return changes
    if refuse_unclear and not DAY_RE.search(text):
        raise HoursError("Which days do you want to change?\n\n" + USAGE)
    if use_model:
        guessed = [(parse_days(c.get("days", "")), parse_hours(str(c.get("hours", ""))))
                   for c in _ask_model(text, current, allow_none=refuse_unclear)]
        if guessed and all(d and h for d, h in guessed):
            return guessed
    raise HoursError("Sorry, I couldn't understand that.\n\n" + USAGE)


# ------------------------------------------------------------------ apply
def apply(items: list[str], changes: list[tuple[list[int], str]]) -> list[str]:
    """Current list items + changes -> new list items, grouped again."""
    per_day: dict[int, str] = {}
    extras = []   # rows we can't read as days (e.g. "Public holidays: Closed") stay unchanged
    for item in items:
        label, colon, value = item.partition(": ")
        days = parse_days(label) if colon else None
        if days and DAY_RE.sub("", label).strip(" –-—,&and") == "":
            for d in days:
                per_day[d] = value
        else:
            extras.append(item)
    for days, hours in changes:
        for d in days:
            per_day[d] = hours

    out, d = [], 0
    while d < 7:
        if d not in per_day:
            d += 1
            continue
        end = d
        while end + 1 < 7 and per_day.get(end + 1) == per_day[d]:
            end += 1
        label = DAYS[d] if end == d else f"{DAYS[d]} {DASH} {DAYS[end]}"
        out.append(f"{label}: {per_day[d]}")
        d = end + 1
    return out + extras


def _per_day(items: list[str]) -> dict[int, str]:
    out = {}
    for item in items:
        label, _, value = item.partition(": ")
        for d in parse_days(label) or []:
            out[d] = value
    return out


def preview(old: list[str], new: list[str]) -> str:
    """Mark a row as changed only if one of its days really got different hours."""
    before = _per_day(old)
    after = []
    for item in new:
        label, _, value = item.partition(": ")
        days = parse_days(label) or []
        changed = any(before.get(d) != value for d in days) if days else item not in old
        after.append(f"{item}   ← changed" if changed else item)
    return ("🕐 Opening hours preview\n\nBEFORE:\n" + "\n".join(old)
            + "\n\nAFTER:\n" + "\n".join(after))
