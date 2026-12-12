"""Offline tests for Phase 4 edits (/color, /about). WordPress is faked."""
import pytest

import app.bot_edits as bot_module
import app.bot as bot_main
from app import color_edit, page_edit
from app.page_edit import SectionChange
from tests.test_bot import OWNER, FakeBot, msg

PALETTE = [{"name": "Olive", "color": "#5B6B3A"}, {"name": "Terracotta", "color": "#B8603A"}]
COLORS = {"targets": {"button": {"label": "Button background", "value": "#5B6B3A", "name": "Olive"},
                      "button_text": {"label": "Button text", "value": "#FBF8F2", "name": "Cream"}},
          "palette": PALETTE}


def press(user_id, data):
    return {"update_id": 2, "callback_query": {"id": "c", "from": {"id": user_id}, "data": data,
                                               "message": {"message_id": 5,
                                                           "chat": {"id": user_id, "type": "private"}}}}


def button(bot, action):
    return next(b["callback_data"] for row in bot.buttons for b in row
                if b["callback_data"].startswith(action + ":"))


# ------------------------------------------------------------------ /color parsing
@pytest.mark.parametrize("text, target, color", [
    ("make the button to red color", "button", "#D32F2F"),
    ("button text white", "button_text", "#FFFFFF"),
    ("change the buttons from olive to terracotta", "button", "#B8603A"),
    ("button hover #b8603a", "button_hover", "#B8603A"),
    ("button hover #fff", "button_hover", "#FFFFFF"),
    ("links dark blue", "link", "#0D47A1"),
    ("headings navy", "heading", "#1A237E"),
    ("page background cream", "background", "#FBF8F2"),
    ("make the text charcoal", "text", "#36454F"),
])
def test_color_parse(text, target, color):
    change = color_edit.parse(text, PALETTE, use_model=False)
    assert (change.target, change.color) == (target, color)


def test_color_parse_unclear_asks_again():
    with pytest.raises(color_edit.ParseError):
        color_edit.parse("make it nicer", PALETTE, use_model=False)


def test_model_answer_is_validated(monkeypatch):
    monkeypatch.setattr(color_edit, "_ask_model",
                        lambda t, **kw: {"target": "everything", "color": "<script>"})
    with pytest.raises(color_edit.ParseError):
        color_edit.parse("make the buttons nicer", PALETTE)


# ------------------------------------------------------------------ refusal fix
def test_unclear_request_is_refused_without_asking_the_model(monkeypatch):
    monkeypatch.setattr(color_edit, "_ask_model", lambda t, **kw: pytest.fail("model was asked"))
    for text in ("make it nicer", "delete the about page", "change the color"):
        with pytest.raises(color_edit.ParseError):
            color_edit.parse(text, PALETTE)


def test_model_can_say_none(monkeypatch):
    seen = {}
    monkeypatch.setattr(color_edit, "_ask_model",
                        lambda t, **kw: seen.update(kw) or {"target": "button", "color": "none"})
    with pytest.raises(color_edit.ParseError):
        color_edit.parse("make the buttons transparent", PALETTE)
    assert seen["allow_none"] is True


def test_old_behaviour_still_available_for_the_paper(monkeypatch):
    monkeypatch.setattr(color_edit, "_ask_model", lambda t, **kw: {"target": "button", "color": "#D32F2F"})
    change = color_edit.parse("make it nicer", PALETTE, refuse_unclear=False)
    assert (change.target, change.color) == ("button", "#D32F2F")


def test_hours_without_a_day_are_refused(monkeypatch):
    monkeypatch.setattr(hours_edit, "_ask_model", lambda t, c, **kw: pytest.fail("model was asked"))
    for text in ("open later", "make it nicer", "hours"):
        with pytest.raises(hours_edit.HoursError):
            hours_edit.parse_request(text, ["Monday: Closed"])


def test_low_contrast_warning():
    change = color_edit.ColorChange("button", "#FFFFFF", "white")
    assert "Hard to read" in color_edit.preview_text(change, COLORS["targets"])
    change = color_edit.ColorChange("button", "#D32F2F", "red")
    assert "Hard to read" not in color_edit.preview_text(change, COLORS["targets"])


# ------------------------------------------------------------------ /color bot flow
def test_color_needs_approval_and_button_works_once(monkeypatch):
    published = []
    monkeypatch.setattr(bot_module.wp_styles, "get_colors", lambda: COLORS)
    monkeypatch.setattr(bot_module.wp_styles, "set_color", lambda t, c: published.append((t, c)) or {
        "target": t, "label": "Button background", "old": {"value": "#5B6B3A"}, "new": {"value": c}})
    b = FakeBot()
    b.handle_update(msg(OWNER, "/color make the button red"))
    assert "preview" in b.sent[-1][1] and published == []
    token = button(b, "ok")
    b.handle_update(press(999, token))          # a stranger can't approve
    assert published == []
    b.handle_update(press(OWNER, token))
    b.handle_update(press(OWNER, token))        # second press does nothing
    assert published == [("button", "#D32F2F")]
    assert "expired" in b.sent[-1][1]


def test_color_cancel(monkeypatch):
    monkeypatch.setattr(bot_module.wp_styles, "get_colors", lambda: COLORS)
    monkeypatch.setattr(bot_module.wp_styles, "set_color", lambda t, c: pytest.fail("published"))
    b = FakeBot()
    b.handle_update(msg(OWNER, "/color make the button red"))
    b.handle_update(press(OWNER, button(b, "no")))
    assert "Cancelled" in b.sent[-1][1]


# ------------------------------------------------------------------ /about
RAW = ('<!-- wp:heading {"anchor":"about"} -->\n<h2 class="wp-block-heading" id="about">About us</h2>\n'
       '<!-- /wp:heading -->\n\n<!-- wp:paragraph -->\n<p>Olive &amp; Thyme since 2015.</p>\n'
       '<!-- /wp:paragraph -->\n\n<!-- wp:paragraph -->\n<p>48 seats.</p>\n<!-- /wp:paragraph -->'
       '\n\n<!-- wp:separator -->\n<hr/>\n<!-- /wp:separator -->')


def test_find_section_and_rebuild_is_identical():
    s = page_edit.find_section(RAW, "about")
    assert s.paragraphs == ["Olive & Thyme since 2015.", "48 seats."]
    assert RAW[:s.start] + page_edit.to_blocks(s.paragraphs) + RAW[s.end:] == RAW


def test_new_text_is_escaped_not_html():
    blocks = page_edit.to_blocks(["Hi <script>alert(1)</script> & welcome"])
    assert "<script>" not in blocks and "&lt;script&gt;" in blocks


def test_split_paragraphs():
    assert page_edit.split_paragraphs("One\nline two\n\n\nThree") == ["One\nline two", "Three"]
    with pytest.raises(page_edit.PageEditError):
        page_edit.split_paragraphs("   ")


def fake_about(monkeypatch, published):
    section = page_edit.find_section(RAW, "about", page_id=20)
    monkeypatch.setattr(bot_module.page_edit, "get_section", lambda anchor: section)
    monkeypatch.setattr(bot_module.page_edit, "publish", lambda ch: published.append(ch) or "http://x/")


def test_about_replace_flow(monkeypatch):
    published: list[SectionChange] = []
    fake_about(monkeypatch, published)
    monkeypatch.setattr(bot_main, "answer", lambda q: pytest.fail("text went to Q&A"))
    b = FakeBot()
    b.handle_update(msg(OWNER, "/about"))
    assert "48 seats." in b.sent[-1][1]                    # shows the original text
    b.handle_update(press(OWNER, button(b, "replace")))
    b.handle_update(msg(OWNER, "New about text.\n\nSecond paragraph."))
    assert "BEFORE" in b.sent[-1][1] and published == []    # preview, nothing published yet
    b.handle_update(press(OWNER, button(b, "ok")))
    assert published[0].new == ["New about text.", "Second paragraph."]
    assert published[0].old == ["Olive & Thyme since 2015.", "48 seats."]


def test_about_add_flow(monkeypatch):
    published: list[SectionChange] = []
    fake_about(monkeypatch, published)
    b = FakeBot()
    b.handle_update(msg(OWNER, "/about"))
    b.handle_update(press(OWNER, button(b, "add")))
    b.handle_update(msg(OWNER, "Dogs welcome."))
    b.handle_update(press(OWNER, button(b, "ok")))
    assert published[0].new == ["Olive & Thyme since 2015.", "48 seats.", "Dogs welcome."]


def test_about_cancel_then_text_is_a_question_again(monkeypatch):
    published: list[SectionChange] = []
    fake_about(monkeypatch, published)
    asked = []
    monkeypatch.setattr(bot_main, "answer",
                        lambda q: asked.append(q) or {"reply": "A", "sources": [], "used_fallback": False})
    b = FakeBot()
    b.handle_update(msg(OWNER, "/about"))
    b.handle_update(press(OWNER, button(b, "replace")))
    b.handle_update(msg(OWNER, "/cancel"))
    b.handle_update(msg(OWNER, "When are you open?"))
    assert asked == ["When are you open?"] and published == []


# ------------------------------------------------------------------ /hours
from app import hours_edit  # noqa: E402

HOURS = ["Monday: Closed", "Tuesday – Thursday: 11:00 – 22:00", "Friday: 11:00 – 23:00",
         "Saturday: 12:00 – 23:00", "Sunday: 12:00 – 20:00"]
HOURS_RAW = ('<!-- wp:heading {"anchor":"hours"} -->\n<h2 class="wp-block-heading" id="hours">Opening hours</h2>\n'
             '<!-- /wp:heading -->\n' + page_edit.to_list_block(HOURS)[1:] +
             '\n<!-- wp:paragraph -->\n<p>Kitchen closes one hour before.</p>\n<!-- /wp:paragraph -->\n</div>')


@pytest.mark.parametrize("text, expected", [
    ("Wednesday: Closed", "11:00 – 22:00|Wednesday: Closed|Thursday: 11:00 – 22:00"),
    ("Friday: 11-24", "Friday: 11:00 – 24:00"),
    ("Monday – Friday: 10-22", "Monday – Friday: 10:00 – 22:00"),
    ("weekend 12:00 - 20:00", "Saturday – Sunday: 12:00 – 20:00"),
    ("Sunday 11am - 6pm", "Sunday: 11:00 – 18:00"),
    ("sat and sun closed", "Saturday – Sunday: Closed"),
    ("fri: 22-02", "Friday: 22:00 – 02:00"),
    ("Fri - Mon 9.30 - midnight", "Monday: 09:30 – 24:00"),
])
def test_hours_changes(text, expected):
    new = hours_edit.apply(HOURS, hours_edit.parse_request(text, HOURS, use_model=False))
    assert expected in "|".join(new)


def test_hours_unchanged_list_stays_identical():
    assert hours_edit.apply(HOURS, []) == HOURS


@pytest.mark.parametrize("text", ["Monday: 25-30", "Friday: 22-22", "Funday: 10-12", "open later"])
def test_hours_nonsense_is_rejected(text):
    with pytest.raises(hours_edit.HoursError):
        hours_edit.parse_request(text, HOURS, use_model=False)


def test_hours_preview_marks_only_real_changes():
    new = hours_edit.apply(HOURS, [([2], "Closed")])
    text = hours_edit.preview(HOURS, new)
    assert "Wednesday: Closed   ← changed" in text
    assert "Tuesday: 11:00 – 22:00   ←" not in text


def test_hours_section_round_trip():
    s = page_edit.find_section(HOURS_RAW, "hours")
    assert s.items == HOURS and s.paragraphs == ["Kitchen closes one hour before."]
    rebuilt = HOURS_RAW[:s.list_start] + page_edit.to_list_block(s.items, s.sep) + HOURS_RAW[s.list_end:]
    assert rebuilt == HOURS_RAW


def test_hours_bot_flow(monkeypatch):
    published: list[SectionChange] = []
    section = page_edit.find_section(HOURS_RAW, "hours", page_id=20)
    monkeypatch.setattr(bot_module.page_edit, "get_section", lambda anchor: section)
    monkeypatch.setattr(bot_module.page_edit, "publish", lambda ch: published.append(ch) or "http://x/")
    monkeypatch.setattr(hours_edit, "_ask_model", lambda t, c, **kw: [])
    b = FakeBot()
    b.handle_update(msg(OWNER, "/hours"))
    assert "Tuesday – Thursday" in b.sent[-1][1]
    b.handle_update(press(OWNER, button(b, "hours")))
    b.handle_update(msg(OWNER, "nonsense"))                 # not understood: still waiting
    assert "Which days" in b.sent[-1][1]
    b.handle_update(msg(OWNER, "Wednesday: Closed"))
    assert published == []
    b.handle_update(press(OWNER, button(b, "ok")))
    assert published[0].part == "list" and "Wednesday: Closed" in published[0].new


def test_hours_shortcut(monkeypatch):
    published: list[SectionChange] = []
    section = page_edit.find_section(HOURS_RAW, "hours", page_id=20)
    monkeypatch.setattr(bot_module.page_edit, "get_section", lambda anchor: section)
    monkeypatch.setattr(bot_module.page_edit, "publish", lambda ch: published.append(ch) or "http://x/")
    b = FakeBot()
    b.handle_update(msg(OWNER, "/hours friday 11-24"))
    assert "preview" in b.sent[-1][1]
    b.handle_update(press(OWNER, button(b, "ok")))
    assert "Friday: 11:00 – 24:00" in published[0].new
