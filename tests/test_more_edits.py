"""Offline tests for /address, /menu, /image, /reservations and /undo, with a fake WordPress page."""
import pytest

import app.bot_edits as edits
from app import contact_edit, faq_edit, history, image_edit, menu_edit, page_edit
from tests.test_bot import OWNER, FakeBot, msg
from tests.test_edits import button, press


def heading(text, anchor=None, level=2):
    if anchor:
        return (f'<!-- wp:heading {{"anchor":"{anchor}"}} -->\n<h2 class="wp-block-heading" id="{anchor}">'
                f"{text}</h2>\n<!-- /wp:heading -->")
    return f'<!-- wp:heading {{"level":3}} -->\n<h3 class="wp-block-heading">{text}</h3>\n<!-- /wp:heading -->'


PHONE, EMAIL = "+358 40 123 4567", "hello@example.com"
RAW = "\n\n".join([
    '<!-- wp:cover {"url":"http://x/old.jpg","id":22,"alt":"Old room","dimRatio":50} -->\n'
    '<div class="wp-block-cover alignfull"><span class="bg"></span>'
    '<img class="wp-block-cover__image-background wp-image-22" alt="Old room" src="http://x/old.jpg" '
    'data-object-fit="cover"/><div class="inner">Hi</div></div>\n<!-- /wp:cover -->',
    heading("Menu", "menu"),
    '<!-- wp:columns {"align":"wide"} -->\n<div class="wp-block-columns"><!-- wp:column -->\n<div>\n'
    + "\n".join([heading("Starters"), menu_edit.item_block("Hummus", "With pita", "8.50 €", "V"),
                 menu_edit.item_block("Fried calamari", "With aioli", "12.00 €", ""),
                 heading("Desserts"), menu_edit.item_block("Baklava", "", "7.00 €", "V")])
    + "\n</div>\n<!-- /wp:column --></div>\n<!-- /wp:columns -->",
    page_edit.para_block("V = vegetarian."),
    heading("Address", "location"),
    page_edit.para_block("Address: Rantakatu 12, 00100 Helsinki."),
    page_edit.para_block("5 minutes from the station."),
    f'<!-- wp:paragraph -->\n<p>Phone: <a href="tel:+358401234567">{PHONE}</a><br>'
    f'Email: <a href="mailto:{EMAIL}">{EMAIL}</a></p>\n<!-- /wp:paragraph -->',
    heading("Reservations", "reservations"),
    page_edit.para_block(f"Call {PHONE} or email {EMAIL}."),
    f'<!-- wp:button --><a href="tel:+358401234567">Call us</a><!-- /wp:button -->',
    heading("FAQ", "faq"),
    heading("Can I bring my dog?"), page_edit.para_block("Only on the terrace."),
    heading("Do you have Wi-Fi?"), page_edit.para_block("Yes, it is free."),
])


class FakeWP:
    """Stands in for WordPress: keeps the page in memory and applies changes like publish()."""

    def __init__(self, monkeypatch):
        self.raw, self.fields, self.uploads = RAW, {}, []
        monkeypatch.setattr(edits.page_edit, "get_page",
                            lambda: {"id": 20, "raw": self.raw, "link": "http://x/"})
        monkeypatch.setattr(edits.page_edit, "get_section",
                            lambda anchor: page_edit.find_section(self.raw, anchor, 20))
        monkeypatch.setattr(edits.page_edit, "publish", self.publish)
        monkeypatch.setattr(edits, "page_edit_featured", lambda page_id: 22)
        monkeypatch.setattr(edits.image_edit, "upload", self.upload)

    def publish(self, change):
        self.raw = page_edit.apply_change(self.raw, change)
        self.fields.update(getattr(change, "page_fields", {}) or {})
        return "http://x/"

    def upload(self, data, alt):
        self.uploads.append(alt)
        return {"id": 51, "url": "http://x/new.jpg"}


@pytest.fixture
def wp(monkeypatch):
    return FakeWP(monkeypatch)


def run(bot, *steps):
    """Send messages (str) or press buttons ("@action")."""
    for s in steps:
        if s.startswith("@"):
            bot.handle_update(press(OWNER, button(bot, s[1:])))
        else:
            bot.handle_update(msg(OWNER, s))
    return bot.sent[-1][1]


# ------------------------------------------------------------------ /address
def test_contact_values():
    assert contact_edit.get_contact(RAW) == {"address": "Rantakatu 12, 00100 Helsinki",
                                             "phone": PHONE, "email": EMAIL}


@pytest.mark.parametrize("field, value", [("phone", "call me"), ("phone", "12"),
                                          ("email", "nope"), ("email", "a@b"), ("address", "<b>x</b>")])
def test_contact_validation(field, value):
    with pytest.raises(page_edit.PageEditError):
        contact_edit.build_change(RAW, field, value)


def test_phone_changes_everywhere_and_undo(wp):
    b = FakeBot()
    reply = run(b, "/address", "@phone", "+358 40 765 4321")
    assert "4 places" in reply
    run(b, "@ok")
    assert "123 4567" not in wp.raw and "401234567" not in wp.raw
    assert wp.raw.count("tel:+358407654321") == 2
    run(b, "/undo", "@ok")
    assert wp.raw == RAW


def test_address_notes_keep_locked_lines(wp):
    b = FakeBot()
    run(b, "/address", "@replace", "Tram 2 stops outside.", "@ok")
    texts = [p.text for p in page_edit.find_section(wp.raw, "location").paras]
    assert texts[0].startswith("Address:") and texts[1] == "Tram 2 stops outside."
    assert texts[2].startswith("Phone:") and 'href="tel:' in wp.raw


# ------------------------------------------------------------------ /menu
def test_menu_parse():
    menu = menu_edit.parse_menu(RAW)
    assert [d.name for d in menu.dishes] == ["Hummus", "Fried calamari", "Baklava"]
    assert menu.dishes[2].category == "Desserts" and menu.dishes[0].tags == "V"


@pytest.mark.parametrize("text, summary", [
    ("Hummus 9.50", "Hummus: 8.50 € → 9.50 €"),
    ("change the price of humus to 9,5 €", "Hummus: 8.50 € → 9.50 €"),
    ("calamari 13", "Fried calamari: 12.00 € → 13.00 €"),
])
def test_menu_price(text, summary):
    assert menu_edit.parse_price_change(menu_edit.parse_menu(RAW), text).summary == summary


@pytest.mark.parametrize("text", ["pizza 10", "hummus", "hummus 0", "hummus abc"])
def test_menu_price_errors(text):
    with pytest.raises(page_edit.PageEditError):
        menu_edit.parse_price_change(menu_edit.parse_menu(RAW), text)


@pytest.mark.parametrize("text", ["Pizzas | Margherita | 12", "Starters | Hummus | 5",
                                  "Starters | Soup", "Starters | Soup | 5 | <script>"])
def test_menu_add_errors(text):
    with pytest.raises(page_edit.PageEditError):
        menu_edit.parse_add(menu_edit.parse_menu(RAW), text)


def test_menu_full_flow_and_undo_all(wp):
    b = FakeBot()
    run(b, "/menu", "@price", "Hummus 9.50", "@ok")
    run(b, "/menu", "@newdish", "dessert | Ice cream | Vanilla | 6 | v, gf", "@ok")
    run(b, "/menu", "@editdish", "calamari")
    assert "Fried calamari | With aioli | 12.00 €" in b.sent[-1][1]
    run(b, "Grilled calamari | With aioli | 12.50", "@ok")
    run(b, "/menu", "@remove", "baklava", "@ok")
    names = [d.name for d in menu_edit.parse_menu(wp.raw).dishes]
    assert names == ["Hummus", "Grilled calamari", "Ice cream"]
    ice = menu_edit.find_dish(menu_edit.parse_menu(wp.raw), "ice cream")
    assert (ice.category, ice.price, ice.tags) == ("Desserts", "6.00 €", "V, GF")
    for _ in range(4):
        run(b, "/undo", "@ok")
    assert wp.raw == RAW
    assert run(b, "/undo") == "There is nothing to undo."


def test_menu_wrong_dish_keeps_waiting(wp):
    b = FakeBot()
    run(b, "/menu", "@price", "pizza 10")
    assert "can't find" in b.sent[-1][1]
    run(b, "hummus 10", "@ok")
    assert "10.00 €" in wp.raw


# ------------------------------------------------------------------ /image
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 100


def photo_msg(caption=""):
    return {"update_id": 1, "message": {"from": {"id": OWNER}, "caption": caption,
                                        "photo": [{"file_id": "s", "width": 90}, {"file_id": "b", "width": 2000}],
                                        "chat": {"id": OWNER, "type": "private"}}}


class PhotoBot(FakeBot):
    def download_file(self, file_id):
        assert file_id == "b"        # the biggest size
        return self.file_data

    file_data = JPEG


def test_image_type_check():
    assert image_edit.image_type(JPEG)[0] == "image/jpeg"
    with pytest.raises(page_edit.PageEditError):
        image_edit.image_type(b"<html>not a photo</html>")


def test_image_flow_and_undo(wp):
    b = PhotoBot()
    b.handle_update(photo_msg())
    assert "send /image first" in b.sent[-1][1] and wp.uploads == []
    run(b, "/image")
    b.handle_update(photo_msg("Our terrace"))
    assert "preview" in b.sent[-1][1] and wp.uploads == []     # nothing uploaded before Approve
    run(b, "@ok")
    cover = image_edit.current_cover(wp.raw)
    assert (cover["id"], cover["url"], cover["alt"]) == (51, "http://x/new.jpg", "Our terrace")
    assert 'wp-image-51' in wp.raw and 'src="http://x/new.jpg"' in wp.raw and wp.fields["featured_media"] == 51
    run(b, "/undo", "@ok")
    assert wp.raw == RAW and wp.fields["featured_media"] == 22


def test_image_rejects_non_photos(wp):
    b = PhotoBot()
    b.file_data = b"MZ fake program"
    run(b, "/image")
    b.handle_update(photo_msg())
    assert "JPG, PNG or WebP" in b.sent[-1][1] and wp.uploads == []


# ------------------------------------------------------------------ /reservations + /undo
def test_reservations_text(wp):
    b = FakeBot()
    run(b, "/reservations", "@add", "Groups welcome.", "@ok")
    assert page_edit.find_section(wp.raw, "reservations").paragraphs[-1] == "Groups welcome."


def test_undo_stops_if_page_changed_meanwhile(wp):
    b = FakeBot()
    run(b, "/menu", "@price", "Hummus 9.50", "@ok")
    wp.raw = wp.raw.replace("9.50 €", "11.00 €")          # someone edits in WP admin
    reply = run(b, "/undo", "@ok")
    assert "Not published" in reply and "11.00 €" in wp.raw


def test_undo_skips_undone_entries():
    history.record({"kind": "snippet", "pairs": [["a", "b"]], "summary": "one"})
    history.record({"kind": "snippet", "pairs": [["c", "d"]], "summary": "two"})
    second = history.last_undoable()
    assert second["summary"] == "two"
    history.record({"kind": "snippet", "pairs": [["d", "c"]], "summary": "x", "undoes": second["id"]})
    assert history.last_undoable()["summary"] == "one"


# ------------------------------------------------------------------ /faq
def test_faq_parse():
    faq = faq_edit.parse_faq(RAW)
    assert [(q.number, q.question, q.answer) for q in faq.items] == [
        (1, "Can I bring my dog?", ["Only on the terrace."]), (2, "Do you have Wi-Fi?", ["Yes, it is free."])]


@pytest.mark.parametrize("text", ["Is there parking?", "Hi\nAn answer", "  \n  "])
def test_faq_add_needs_question_and_answer(text):
    with pytest.raises(page_edit.PageEditError):
        faq_edit.build_add(faq_edit.parse_faq(RAW), text)


def test_faq_find():
    faq = faq_edit.parse_faq(RAW)
    assert faq_edit.find(faq, "2").question == "Do you have Wi-Fi?"
    assert faq_edit.find(faq, "dog").number == 1
    assert faq_edit.find(faq, "wifi").number == 2      # ignores the hyphen in "Wi-Fi"
    for bad in ("7", "pizza"):
        with pytest.raises(page_edit.PageEditError):
            faq_edit.find(faq, bad)


def test_faq_flow_and_undo(wp):
    b = FakeBot()
    run(b, "/faq", "@faqadd", "Is there parking?\nYes, 200 metres away.", "@ok")
    run(b, "/faq", "@faqedit", "dog")
    assert "Can I bring my dog?\nOnly on the terrace." in b.sent[-1][1]
    run(b, "Can I bring my dog?\nDogs are welcome inside too.", "@ok")
    run(b, "/faq", "@faqdel", "2", "@ok")
    faq = faq_edit.parse_faq(wp.raw)
    assert [q.question for q in faq.items] == ["Can I bring my dog?", "Is there parking?"]
    assert faq.items[0].answer == ["Dogs are welcome inside too."]
    for _ in range(3):
        run(b, "/undo", "@ok")
    assert wp.raw == RAW


def test_faq_text_with_html_is_escaped(wp):
    b = FakeBot()
    run(b, "/faq", "@faqadd", "Any <b>deals</b>?\nSee <script>x</script>", "@ok")
    assert "<script>" not in wp.raw and "&lt;script&gt;" in wp.raw
