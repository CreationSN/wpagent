"""Phase 5: private visitor analytics, stored locally in data/analytics.sqlite3.

Flow:  visitor's browser -> WordPress (/wp-json/site-stats/v1/collect) -> FastAPI
       (/analytics/collect) -> SQLite.   Read back with /stats in Telegram or the WP dashboard.

Privacy by design:
- no cookies, no IP addresses, no user agents are stored
- WordPress sends only a daily visitor code (hash of IP + browser + a secret that changes
  every day), so we can count unique visitors per day but can't follow anyone across days
- data older than KEEP_DAYS is deleted automatically
"""
import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("analytics")

DB_FILE = Path(__file__).resolve().parent.parent / "data" / "analytics.sqlite3"
KEEP_DAYS = 180
MAX_EVENTS_PER_VISITOR_PER_DAY = 500   # stops one script from flooding the database
EVENT_TYPES = ("pageview", "section", "click")

_lock = threading.Lock()
_last_cleanup: date | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id       INTEGER PRIMARY KEY,
    ts       TEXT NOT NULL,              -- UTC time, ISO format
    day      TEXT NOT NULL,              -- local date, YYYY-MM-DD (for daily counts)
    visitor  TEXT NOT NULL,              -- daily anonymous code from WordPress
    device   TEXT NOT NULL,              -- 'mobile' or 'desktop'
    type     TEXT NOT NULL,              -- 'pageview', 'section' or 'click'
    path     TEXT NOT NULL DEFAULT '',   -- page, e.g. '/'
    section  TEXT NOT NULL DEFAULT '',   -- e.g. 'Menu'
    label    TEXT NOT NULL DEFAULT '',   -- click target, e.g. 'Call us'
    referrer TEXT NOT NULL DEFAULT ''    -- other website the visitor came from, e.g. 'google.com'
);
CREATE INDEX IF NOT EXISTS events_day ON events(day, type);
CREATE INDEX IF NOT EXISTS events_visitor ON events(day, visitor);
"""


@contextmanager
def _db():
    """Open the database, commit at the end, and always close it."""
    DB_FILE.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(DB_FILE, timeout=10)
    try:
        con.row_factory = sqlite3.Row
        con.executescript(_SCHEMA)
        with con:
            yield con
    finally:
        con.close()


def _today() -> date:
    return datetime.now().astimezone().date()


def _clip(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


# ------------------------------------------------------------------ writing
def record(visitor: str, device: str, events: list[dict], now: datetime | None = None) -> int:
    """Save a batch of events from one visitor. Returns how many were stored."""
    global _last_cleanup
    now = now or datetime.now(timezone.utc)
    day = now.astimezone().date().isoformat()
    ts = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    visitor = _clip(visitor, 32)
    device = "mobile" if device == "mobile" else "desktop"
    rows = [(ts, day, visitor, device, e.get("type"), _clip(e.get("path"), 200),
             _clip(e.get("section"), 80), _clip(e.get("label"), 80), _clip(e.get("referrer"), 100))
            for e in events if e.get("type") in EVENT_TYPES]
    if not visitor or not rows:
        return 0

    with _lock, _db() as con:
        used = con.execute("SELECT COUNT(*) FROM events WHERE day = ? AND visitor = ?",
                           (day, visitor)).fetchone()[0]
        rows = rows[: max(0, MAX_EVENTS_PER_VISITOR_PER_DAY - used)]
        con.executemany("INSERT INTO events (ts, day, visitor, device, type, path, section, label,"
                        " referrer) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        if _last_cleanup != _today():   # once a day: forget old data
            cutoff = (_today() - timedelta(days=KEEP_DAYS)).isoformat()
            deleted = con.execute("DELETE FROM events WHERE day < ?", (cutoff,)).rowcount
            if deleted:
                log.info("Deleted %s analytics events older than %s days", deleted, KEEP_DAYS)
            _last_cleanup = _today()
    return len(rows)


# ------------------------------------------------------------------ reading
def _count_visitors(con, start: str, end: str) -> int:
    return con.execute("SELECT COUNT(DISTINCT day || visitor) FROM events WHERE day BETWEEN ? AND ?",
                       (start, end)).fetchone()[0]


def summary(days: int = 7, today: date | None = None) -> dict:
    """Numbers for the last `days` days (today included).

    A "visitor" = one person on one day (we can't recognise people across days, on purpose).
    """
    today = today or _today()
    start, end = (today - timedelta(days=days - 1)).isoformat(), today.isoformat()
    prev_start = (today - timedelta(days=2 * days - 1)).isoformat()
    prev_end = (today - timedelta(days=days)).isoformat()
    period = "day BETWEEN ? AND ?"

    with _db() as con:
        def rows(sql: str, *extra) -> list[sqlite3.Row]:
            return con.execute(sql, (start, end, *extra)).fetchall()

        visitors = _count_visitors(con, start, end)
        pageviews = rows(f"SELECT COUNT(*) FROM events WHERE {period} AND type = 'pageview'")[0][0]
        per_day = {r["day"]: r["n"] for r in rows(
            f"SELECT day, COUNT(DISTINCT visitor) n FROM events WHERE {period} GROUP BY day")}
        pages = rows(f"SELECT path, COUNT(*) n FROM events WHERE {period} AND type = 'pageview' "
                     "GROUP BY path ORDER BY n DESC LIMIT 5")
        sections = rows(f"SELECT section, COUNT(DISTINCT day || visitor) n FROM events "
                        f"WHERE {period} AND type = 'section' AND section != '' "
                        "GROUP BY section ORDER BY n DESC LIMIT 12")
        clicks = rows(f"SELECT label, section, COUNT(*) n FROM events WHERE {period} "
                      "AND type = 'click' GROUP BY label, section ORDER BY n DESC LIMIT 8")
        devices = rows(f"SELECT device, COUNT(DISTINCT day || visitor) n FROM events "
                       f"WHERE {period} GROUP BY device")
        referrers = rows(f"SELECT CASE referrer WHEN '' THEN 'Direct / unknown' ELSE referrer END "
                         f"source, COUNT(DISTINCT day || visitor) n FROM events WHERE {period} "
                         "AND type = 'pageview' GROUP BY source ORDER BY n DESC LIMIT 5")
        prev_visitors = _count_visitors(con, prev_start, prev_end)

    def pct(n: int) -> int:
        return round(100 * n / visitors) if visitors else 0

    return {
        "days": days, "from": start, "to": end,
        "visitors": visitors, "pageviews": pageviews, "prev_visitors": prev_visitors,
        "per_day": [{"day": (today - timedelta(days=i)).isoformat(),
                     "visitors": per_day.get((today - timedelta(days=i)).isoformat(), 0)}
                    for i in range(days - 1, -1, -1)],
        "pages": [{"path": r["path"] or "/", "views": r["n"]} for r in pages],
        "sections": [{"name": r["section"], "visitors": r["n"], "percent": pct(r["n"])}
                     for r in sections],
        "clicks": [{"label": r["label"] or "(no text)", "section": r["section"], "count": r["n"]}
                   for r in clicks],
        "devices": {r["device"]: r["n"] for r in devices},
        "referrers": [{"source": r["source"], "visitors": r["n"]} for r in referrers],
    }


# ------------------------------------------------------------------ Telegram text
def _bar(percent: int, width: int = 10) -> str:
    filled = round(percent * width / 100)
    return "█" * filled + "░" * (width - filled)


def _nice_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b')}"


def format_summary(s: dict) -> str:
    """Plain-text report for Telegram."""
    if s["days"] == 1:
        title = f"📊 Website stats – today ({_nice_date(s['to'])})"
        compare = "yesterday"
    else:
        title = (f"📊 Website stats – last {s['days']} days "
                 f"({_nice_date(s['from'])} – {_nice_date(s['to'])})")
        compare = f"the {s['days']} days before"
    if not s["visitors"]:
        return (title + "\n\nNo visitors yet in this period.\n\n"
                "Tip: visits by logged-in WordPress users are not counted. Open the site in a "
                "private browser window to test it.")

    lines = [title, ""]
    change = ""
    if s["prev_visitors"]:
        diff = round(100 * (s["visitors"] - s["prev_visitors"]) / s["prev_visitors"])
        arrow = "↑" if diff > 0 else "↓" if diff < 0 else "→"
        change = f" ({arrow} {abs(diff)}% vs {compare})"
    lines.append(f"👥 Visitors: {s['visitors']}{change}")
    lines.append(f"📄 Page views: {s['pageviews']}")
    total = sum(s["devices"].values()) or 1
    mobile = round(100 * s["devices"].get("mobile", 0) / total)
    lines.append(f"📱 Mobile {mobile}% · 💻 Desktop {100 - mobile}%")

    if 1 < s["days"] <= 14:
        lines.append("📅 Per day: " + " · ".join(str(d["visitors"]) for d in s["per_day"])
                     + " (oldest → today)")

    if s["sections"]:
        lines += ["", "Sections people saw (% of visitors):"]
        lines += [f"{_bar(x['percent'])} {x['percent']}% {x['name']}" for x in s["sections"]]
    if s["clicks"]:
        lines += ["", "Top clicks:"]
        lines += [f"{i}. {c['label']}" + (f" ({c['section']})" if c["section"] else "")
                  + f" – {c['count']}" for i, c in enumerate(s["clicks"], 1)]
    if len(s["pages"]) > 1:
        lines += ["", "Top pages:"]
        lines += [f"{p['path']} – {p['views']} views" for p in s["pages"]]
    if s["referrers"]:
        lines += ["", "Where visitors came from:"]
        lines += [f"{r['source']} – {r['visitors']}" for r in s["referrers"]]
    return "\n".join(lines)
