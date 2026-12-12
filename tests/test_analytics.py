"""Offline tests for Phase 5 analytics (SQLite in a temp folder) and the /stats command."""
from datetime import date, datetime, timedelta, timezone

import pytest

from app import analytics
from app.bot import stats_days
from tests.test_bot import FakeBot, OWNER, msg

TODAY = date(2026, 12, 1)


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(analytics, "DB_FILE", tmp_path / "analytics.sqlite3")


def at(days_ago: int) -> datetime:
    d = TODAY - timedelta(days=days_ago)
    return datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc)


def visit(visitor, days_ago=0, device="desktop", sections=(), clicks=(), referrer=""):
    events = [{"type": "pageview", "path": "/", "referrer": referrer}]
    events += [{"type": "section", "path": "/", "section": s} for s in sections]
    events += [{"type": "click", "path": "/", "section": s, "label": l} for s, l in clicks]
    return analytics.record(visitor, device, events, now=at(days_ago))


def test_summary_counts_visitors_sections_and_clicks():
    visit("aaaaaaaa", device="mobile", sections=["Menu", "Opening hours"],
          clicks=[("Reservations", "Phone call")], referrer="google.com")
    visit("bbbbbbbb", sections=["Menu"], clicks=[("Reservations", "Phone call")])
    visit("cccccccc", days_ago=1)
    visit("aaaaaaaa", days_ago=1)            # same code on another day = another visit
    visit("dddddddd", days_ago=10)           # outside the 7-day window

    s = analytics.summary(7, today=TODAY)
    assert s["visitors"] == 4
    assert s["pageviews"] == 4
    assert s["sections"][0] == {"name": "Menu", "visitors": 2, "percent": 50}
    assert s["clicks"][0] == {"label": "Phone call", "section": "Reservations", "count": 2}
    assert s["devices"] == {"mobile": 1, "desktop": 3}
    assert {"source": "google.com", "visitors": 1} in s["referrers"]
    assert s["per_day"][-1] == {"day": "2026-12-01", "visitors": 2}
    assert s["prev_visitors"] == 1

    today = analytics.summary(1, today=TODAY)
    assert today["visitors"] == 2 and today["prev_visitors"] == 2


def test_unknown_event_types_and_empty_visitor_are_ignored():
    assert analytics.record("aaaaaaaa", "desktop", [{"type": "hack"}], now=at(0)) == 0
    assert analytics.record("", "desktop", [{"type": "pageview"}], now=at(0)) == 0


def test_one_visitor_cannot_flood_the_database(monkeypatch):
    monkeypatch.setattr(analytics, "MAX_EVENTS_PER_VISITOR_PER_DAY", 5)
    events = [{"type": "click", "label": "x"}] * 4
    assert analytics.record("aaaaaaaa", "desktop", events, now=at(0)) == 4
    assert analytics.record("aaaaaaaa", "desktop", events, now=at(0)) == 1
    assert analytics.record("aaaaaaaa", "desktop", events, now=at(0)) == 0


def test_long_values_are_cut():
    analytics.record("aaaaaaaa", "desktop",
                     [{"type": "click", "label": "x" * 500, "section": "  Menu \n "}], now=at(0))
    click = analytics.summary(1, today=TODAY)["clicks"][0]
    assert len(click["label"]) == 80 and click["section"] == "Menu"


def test_format_summary_text():
    visit("aaaaaaaa", sections=["Menu"], clicks=[("Reservations", "Phone call")])
    visit("bbbbbbbb", device="mobile")
    text = analytics.format_summary(analytics.summary(7, today=TODAY))
    assert "Visitors: 2" in text
    assert "█████░░░░░ 50% Menu" in text
    assert "1. Phone call (Reservations) – 1" in text
    assert "Mobile 50%" in text


def test_format_summary_without_visitors():
    assert "No visitors yet" in analytics.format_summary(analytics.summary(7, today=TODAY))


@pytest.mark.parametrize("text, days", [("/stats", 7), ("/stats today", 1), ("/stats 30", 30),
                                        ("/stats month", 30), ("/stats 9999", 365),
                                        ("/stats abc", 7)])
def test_stats_days(text, days):
    assert stats_days(text) == days


def test_stats_command_replies_to_owner_only():
    b = FakeBot()
    b.handle_update(msg(OWNER, "/stats"))
    assert "Website stats" in b.sent[-1][1]
    b.sent.clear()
    b.handle_update(msg(999, "/stats"))
    assert b.sent == []
