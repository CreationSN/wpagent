"""Website edits from Telegram: /about /hours /address /menu /reservations /color /image /undo.

Every edit follows the same safe steps:
  1. show what is on the website now (and buttons to choose what to change)
  2. the user sends the new text / photo        (self.waiting holds the step)
  3. preview with ✅ Approve & Publish / ❌ Cancel (self.pending holds the change)
  4. on Approve: check the page didn't change meanwhile, save, log it for /undo

TelegramBot (bot.py) inherits from EditFlows, so `self.send`, `self.edit` etc. come from there.
"""
import logging
import secrets
import time

from . import (color_edit, contact_edit, faq_edit, history, hours_edit, image_edit, menu_edit,
               page_edit, undo, wp_styles)
from .config import settings
from .page_edit import PageEditError, SectionChange, SnippetChange

log = logging.getLogger("bot")

PENDING_TTL = 15 * 60   # buttons and "send me the text" steps work for 15 minutes
TITLES = undo.SECTION_TITLES

EDIT_HELP = (
    "Edit the website:\n"
    "/about - About us text\n"
    "/hours - opening hours, e.g. /hours Wednesday: Closed\n"
    "/address - address, phone, email and directions\n"
    "/menu - prices, add / remove / edit dishes, menu notes\n"
    "/reservations - booking text\n"
    "/faq - add, edit or remove questions\n"
    "/color - colors, e.g. /color make the buttons red\n"
    "/image - change the big photo at the top\n"
    "/undo - undo the last change\n"
    "/cancel - stop the current edit"
)

EDIT_COMMANDS = {"/about", "/hours", "/address", "/menu", "/reservations", "/faq", "/color",
                 "/image", "/undo"}


class EditFlows:
    pending: dict[str, dict]
    waiting: dict[int, dict]

    # ------------------------------------------------------------ state helpers
    def add_pending(self, kind: str, change: object,
                    choices: list[tuple[str, str]] | None = None) -> list[list[dict]]:
        """Remember a step that waits for a button press. Returns the buttons (2 per row)."""
        now = time.monotonic()
        for token in [t for t, p in self.pending.items() if p["expires"] < now]:
            del self.pending[token]
        token = secrets.token_urlsafe(8)
        self.pending[token] = {"kind": kind, "change": change, "expires": now + PENDING_TTL}
        choices = (choices or [("ok", "✅ Approve & Publish")]) + [("no", "❌ Cancel")]
        buttons = [{"text": label, "callback_data": f"{action}:{token}"} for action, label in choices]
        return [buttons[i:i + 2] for i in range(0, len(buttons), 2)]

    def wait_for(self, chat_id: int, **state) -> None:
        self.waiting[chat_id] = {**state, "expires": time.monotonic() + PENDING_TTL}

    def try_again(self, chat_id: int, waiting: dict, error: Exception) -> None:
        """The text wasn't usable: say why and keep waiting for a better one."""
        self.waiting[chat_id] = waiting
        self.send(chat_id, f"{error}\n\n/cancel to stop.")

    def preview(self, chat_id: int, text: str, change: object, kind: str = "page") -> None:
        self.send(chat_id, text, buttons=self.add_pending(kind, change))

    # ------------------------------------------------------------ commands
    def handle_edit_command(self, chat_id: int, command: str, args: str) -> bool:
        """Returns False if `command` is not an edit command."""
        if command not in EDIT_COMMANDS:
            return False
        try:
            {
                "/about": lambda: self.start_text_section(chat_id, "about"),
                "/reservations": lambda: self.start_text_section(chat_id, "reservations"),
                "/hours": lambda: self.start_hours(chat_id, args),
                "/address": lambda: self.start_address(chat_id),
                "/menu": lambda: self.start_menu(chat_id),
                "/faq": lambda: self.start_faq(chat_id),
                "/color": lambda: self.start_color(chat_id, args),
                "/image": lambda: self.start_image(chat_id),
                "/undo": lambda: self.start_undo(chat_id),
            }[command]()
        except (PageEditError, wp_styles.StyleError) as e:
            self.send(chat_id, f"⚠️ {e}")
        return True

    def start_text_section(self, chat_id: int, anchor: str) -> None:
        section = page_edit.get_section(anchor)
        current = "\n\n".join(section.paragraphs) or "(empty)"
        buttons = self.add_pending("choice", {"anchor": anchor, "section": section},
                                   [("replace", "✏️ Replace text"), ("add", "➕ Add paragraph")])
        self.send(chat_id, f"📄 This is the current {TITLES[anchor]} text:\n\n{current}\n\n"
                           "What would you like to do?", buttons=buttons)

    def start_hours(self, chat_id: int, request: str) -> None:
        section = page_edit.get_section("hours")
        if section.items is None:
            raise PageEditError("I can't find the opening hours list on the home page.")
        if request.strip():            # "/hours wednesday closed": skip the questions
            self.preview_hours(chat_id, section, request)
            return
        notes = "\n".join(f"• {p}" for p in section.paragraphs) or "(none)"
        buttons = self.add_pending("choice", {"anchor": "hours", "section": section},
                                   [("hours", "🕐 Change hours"), ("replace", "✏️ Replace notes"),
                                    ("add", "➕ Add note")])
        self.send(chat_id, "🕐 These are the current opening hours:\n\n" + "\n".join(section.items)
                  + f"\n\nNotes:\n{notes}\n\nWhat would you like to change?", buttons=buttons)

    def start_address(self, chat_id: int) -> None:
        page = page_edit.get_page()
        contact = contact_edit.get_contact(page["raw"])
        section = page_edit.find_section(page["raw"], "location", page["id"])
        notes = "\n".join(f"• {p}" for p in section.paragraphs) or "(none)"
        buttons = self.add_pending("choice", {"anchor": "location", "section": section},
                                   [("address", "📍 Address"), ("phone", "📞 Phone"),
                                    ("email", "✉️ Email"), ("replace", "✏️ Edit notes"),
                                    ("add", "➕ Add note")])
        self.send(chat_id, f"📍 Address: {contact['address'] or '-'}\n📞 Phone: {contact['phone'] or '-'}\n"
                           f"✉️ Email: {contact['email'] or '-'}\n\nNotes:\n{notes}\n\n"
                           "What would you like to change?", buttons=buttons)

    def start_menu(self, chat_id: int) -> None:
        page = page_edit.get_page()
        menu = menu_edit.parse_menu(page["raw"])
        section = page_edit.find_section(page["raw"], "menu", page["id"])
        notes = "\n".join(f"• {p}" for p in section.paragraphs) or "(none)"
        buttons = self.add_pending("choice", {"anchor": "menu", "section": section},
                                   [("price", "💶 Change price"), ("newdish", "➕ Add dish"),
                                    ("remove", "🗑 Remove dish"), ("editdish", "✏️ Edit dish"),
                                    ("replace", "📝 Menu notes")])
        self.send(chat_id, f"🍽 The current menu:\n\n{menu_edit.show(menu)}\n\nNotes:\n{notes}\n\n"
                           "What would you like to change?", buttons=buttons)

    def start_faq(self, chat_id: int) -> None:
        faq = faq_edit.parse_faq(page_edit.get_page()["raw"])
        choices = [("faqadd", "➕ Add question")]
        if faq.items:
            choices += [("faqedit", "✏️ Edit question"), ("faqdel", "🗑 Remove question")]
        self.send(chat_id, f"❓ The current FAQ:\n\n{faq_edit.show(faq)}\n\nWhat would you like to do?",
                  buttons=self.add_pending("choice", {"anchor": "faq", "section": None}, choices))

    def start_color(self, chat_id: int, request: str) -> None:
        if not request.strip():
            self.send(chat_id, color_edit.USAGE)
            return
        current = wp_styles.get_colors()
        self.typing(chat_id)
        try:
            change = color_edit.parse(request, current.get("palette"))
        except color_edit.ParseError as e:
            self.send(chat_id, str(e))
            return
        self.preview(chat_id, color_edit.preview_text(change, current["targets"]), change, "color")

    def start_image(self, chat_id: int) -> None:
        self.wait_for(chat_id, kind="image")
        self.send(chat_id, "🖼 Send me the new photo for the top of the home page.\n\n"
                           "Tips:\n• A wide (landscape) photo, at least 1600 pixels wide, looks best.\n"
                           "• Add a caption to describe the photo (for blind visitors and Google).\n\n"
                           "/cancel to stop.")

    def start_undo(self, chat_id: int) -> None:
        entry = history.last_undoable()
        if not entry:
            self.send(chat_id, "There is nothing to undo.")
            return
        when = entry.get("time", "")[:16].replace("T", " ")
        self.send(chat_id, f"↩️ Undo the last change? (made {when} UTC)\n\n{undo.describe(entry)}",
                  buttons=self.add_pending("undo", entry, [("ok", "↩️ Undo it")]))

    # ------------------------------------------------------------ button choices
    def choose(self, chat_id: int, action: str, data: dict) -> None:
        anchor, section = data["anchor"], data["section"]
        if action in ("replace", "add"):
            self.wait_for(chat_id, kind="text", anchor=anchor, mode=action, old=section.paragraphs)
            what = "notes" if anchor in ("hours", "location", "menu") else "text"
            if action == "replace":
                self.send(chat_id, f"Send me the new {TITLES[anchor]} {what}.\n"
                                   "Tip: copy the text above, change it, and send it back. "
                                   "An empty line starts a new paragraph.\n\n/cancel to stop.")
            else:
                self.send(chat_id, f"Send me the text to add at the end of {TITLES[anchor]}."
                                   "\n\n/cancel to stop.")
        elif action == "hours":
            self.wait_for(chat_id, kind="hours")
            self.send(chat_id, hours_edit.USAGE + "\n\n/cancel to stop.")
        elif action in contact_edit.FIELDS:
            self.wait_for(chat_id, kind="contact", field=action)
            self.send(chat_id, contact_edit.EXAMPLES[action] + "\n\n/cancel to stop.")
        elif action == "price":
            self.wait_for(chat_id, kind="menu_price")
            self.send(chat_id, "Send the dish and the new price, e.g.\nHummus 9.50\n\n/cancel to stop.")
        elif action == "newdish":
            self.wait_for(chat_id, kind="menu_add")
            self.send(chat_id, menu_edit.ADD_HELP + "\n\n/cancel to stop.")
        elif action == "remove":
            self.wait_for(chat_id, kind="menu_remove")
            self.send(chat_id, "Which dish should I remove? Send its name.\n\n/cancel to stop.")
        elif action == "editdish":
            self.wait_for(chat_id, kind="menu_pick")
            self.send(chat_id, "Which dish do you want to edit? Send its name.\n\n/cancel to stop.")
        elif action == "faqadd":
            self.wait_for(chat_id, kind="faq_add")
            self.send(chat_id, faq_edit.ADD_HELP + "\n\n/cancel to stop.")
        elif action in ("faqedit", "faqdel"):
            self.wait_for(chat_id, kind="faq_pick" if action == "faqedit" else "faq_remove")
            what = "edit" if action == "faqedit" else "remove"
            self.send(chat_id, f"Which question do you want to {what}? Send its number "
                               "(or a few words from it).\n\n/cancel to stop.")

    # ------------------------------------------------------------ the user's next message
    def continue_edit(self, chat_id: int, waiting: dict, text: str) -> None:
        kind = waiting["kind"]
        try:
            if kind == "text":
                self.preview_text_section(chat_id, waiting, text)
            elif kind == "hours":
                if not self.preview_hours(chat_id, page_edit.get_section("hours"), text):
                    self.waiting[chat_id] = waiting
            elif kind == "contact":
                page = page_edit.get_page()
                change, places = contact_edit.build_change(page["raw"], waiting["field"], text)
                where = "1 place" if places == 1 else f"{places} places"
                self.preview(chat_id, f"📍 Contact change preview\n\n{change.summary}\n\n"
                                      f"It will be changed in {where} on the page "
                                      "(text, links and buttons).", change)
            elif kind in ("menu_price", "menu_add", "menu_remove", "menu_pick", "menu_edit"):
                self.continue_menu(chat_id, waiting, text)
            elif kind in ("faq_add", "faq_pick", "faq_edit", "faq_remove"):
                self.continue_faq(chat_id, waiting, text)
            elif kind == "image":
                self.try_again(chat_id, waiting, "Please send a photo (not text).")
        except PageEditError as e:
            self.try_again(chat_id, waiting, e)

    def preview_text_section(self, chat_id: int, waiting: dict, text: str) -> None:
        anchor = waiting["anchor"]
        added = page_edit.split_paragraphs(text)
        new = (waiting["old"] + added) if waiting["mode"] == "add" else added
        section = page_edit.get_section(anchor)
        change = SectionChange(anchor=anchor, page_id=section.page_id, old=waiting["old"], new=new)
        before = "\n\n".join(change.old) or "(empty)"
        if len(before) > 1500:
            before = before[:1500] + "…"
        self.preview(chat_id, f"📝 {TITLES[anchor]} preview\n\nBEFORE:\n{before}\n\n"
                              f"AFTER:\n" + "\n\n".join(change.new), change)

    def preview_hours(self, chat_id: int, section: page_edit.Section, request: str) -> bool:
        """Returns False if the request was not understood."""
        self.typing(chat_id)
        try:
            changes = hours_edit.parse_request(request, section.items)
        except hours_edit.HoursError as e:
            self.send(chat_id, f"{e}\n\n/cancel to stop.")
            return False
        new = hours_edit.apply(section.items, changes)
        if new == section.items:
            self.send(chat_id, "These are already the current opening hours. Nothing to change.")
            return True
        change = SectionChange(anchor="hours", page_id=section.page_id,
                               old=section.items, new=new, part="list")
        self.preview(chat_id, hours_edit.preview(section.items, new), change)
        return True

    def continue_menu(self, chat_id: int, waiting: dict, text: str) -> None:
        kind = waiting["kind"]
        menu = menu_edit.parse_menu(page_edit.get_page()["raw"])
        if kind == "menu_pick":
            dish = menu_edit.find_dish(menu, text)
            self.wait_for(chat_id, kind="menu_edit", dish=dish.name)
            self.send(chat_id, f"This is the dish now:\n\n{dish.line()}\n\n{menu_edit.EDIT_HELP}"
                               "\n\n/cancel to stop.")
            return
        if kind == "menu_price":
            change = menu_edit.parse_price_change(menu, text)
        elif kind == "menu_add":
            change = menu_edit.parse_add(menu, text)
        elif kind == "menu_remove":
            change = menu_edit.parse_remove(menu, text)
        else:
            change = menu_edit.parse_edit(menu, menu_edit.find_dish(menu, waiting["dish"]), text)
        self.preview(chat_id, f"🍽 Menu change preview\n\n{change.summary}", change)

    def continue_faq(self, chat_id: int, waiting: dict, text: str) -> None:
        kind = waiting["kind"]
        faq = faq_edit.parse_faq(page_edit.get_page()["raw"])
        if kind == "faq_pick":
            qa = faq_edit.find(faq, text)
            self.wait_for(chat_id, kind="faq_edit", question=qa.question)
            self.send(chat_id, f"This is question {qa.number} now:\n\n{qa.text()}\n\n"
                               f"{faq_edit.EDIT_HELP}\n\n/cancel to stop.")
            return
        if kind == "faq_add":
            change = faq_edit.build_add(faq, text)
        elif kind == "faq_remove":
            change = faq_edit.build_remove(faq_edit.find(faq, text))
        else:
            qa = next((q for q in faq.items if q.question == waiting["question"]), None)
            if not qa:
                raise PageEditError("That question was changed or removed meanwhile. Send /faq again.")
            change = faq_edit.build_edit(faq, qa, text)
        self.preview(chat_id, f"❓ FAQ change preview\n\n{change.summary}", change)

    # ------------------------------------------------------------ photos
    def handle_photo(self, chat_id: int, message: dict, waiting: dict | None) -> None:
        caption = (message.get("caption") or "").strip()
        from_command = caption.lower().startswith("/image")
        if not (from_command or (waiting and waiting["kind"] == "image")):
            if waiting:
                self.waiting[chat_id] = waiting
            self.send(chat_id, "To change the photo on the website, send /image first "
                               "(or send the photo with the caption /image).")
            return
        alt = image_edit.clean_alt(caption[len("/image"):] if from_command else caption)
        if message.get("photo"):
            photo = message["photo"][-1]            # the biggest size Telegram made
            file_id, width = photo["file_id"], photo.get("width", 0)
        else:
            doc = message["document"]
            if not str(doc.get("mime_type", "")).startswith("image/"):
                if waiting:
                    self.waiting[chat_id] = waiting
                self.send(chat_id, "That file is not a photo. Please send a JPG, PNG or WebP image.")
                return
            if doc.get("file_size", 0) > image_edit.MAX_BYTES:
                self.send(chat_id, "⚠️ The photo is too big (max 10 MB).")
                return
            file_id, width = doc["file_id"], 0
        self.typing(chat_id)
        try:
            data = self.download_file(file_id)
            image_edit.image_type(data)
        except PageEditError as e:
            self.send(chat_id, f"⚠️ {e}")
            return
        lines = ["🖼 Photo preview", "",
                 "Use the photo you just sent as the big photo at the top of the home page?",
                 "", f"Description: {alt}"]
        if alt == image_edit.DEFAULT_ALT:
            lines.append("(Tip: send the photo with a caption to give it a better description.)")
        if width and width < image_edit.MIN_WIDTH:
            lines += ["", f"⚠️ The photo is only {width} pixels wide, so it may look blurry. "
                          "Send it as a File for full quality."]
        self.preview(chat_id, "\n".join(lines), {"data": data, "alt": alt}, kind="image")

    # ------------------------------------------------------------ buttons
    def handle_button(self, cq: dict) -> None:
        message = cq.get("message") or {}
        user_id = (cq.get("from") or {}).get("id")
        chat = message.get("chat") or {}
        if not (self.allowed_user_id and user_id == self.allowed_user_id
                and chat.get("type") == "private"):
            log.warning("Ignored button press from unauthorized user %s", user_id)
            return
        action, _, token = str(cq.get("data", "")).partition(":")
        chat_id, message_id = chat["id"], message.get("message_id")
        pending = self.pending.pop(token, None)   # pop: each button works only once
        if not pending or pending["expires"] < time.monotonic():
            self.ack(cq["id"])
            self.edit(chat_id, message_id, "This preview has expired. Send the command again.")
            return
        if action == "no":
            self.ack(cq["id"], "Cancelled")
            self.waiting.pop(chat_id, None)
            self.edit(chat_id, message_id, "❌ Cancelled. Nothing was changed on the website.")
            return

        kind, change = pending["kind"], pending["change"]
        if kind == "choice":
            self.ack(cq["id"])
            self.remove_buttons(chat_id, message_id)
            self.choose(chat_id, action, change)
            return
        if action != "ok":
            self.ack(cq["id"])
            return
        self.ack(cq["id"], "Publishing…")
        try:
            if kind == "color":
                self.publish_color(chat_id, message_id, change.target, change.color)
            elif kind == "page":
                self.publish_page(chat_id, message_id, change)
            elif kind == "image":
                self.publish_image(chat_id, message_id, change)
            elif kind == "undo":
                self.publish_undo(chat_id, message_id, change)
        except (PageEditError, wp_styles.StyleError) as e:
            self.edit(chat_id, message_id, f"⚠️ Not published: {e}")

    # ------------------------------------------------------------ publishing
    def publish_color(self, chat_id: int, message_id: int, target: str, color: str,
                      undoes: str | None = None) -> None:
        result = wp_styles.set_color(target, color)
        history.record({"kind": "color", **result, **({"undoes": undoes} if undoes else {})})
        old = result.get("old") or {}
        self.edit(chat_id, message_id,
                  f"✅ Published!\n{result['label']}: {old.get('value') or 'theme default'} "
                  f"→ {result['new']['value']}\n\n{settings.wp_base_url}/")
        log.info("Color changed: %s %s -> %s", target, old.get("value"), color)

    def publish_page(self, chat_id: int, message_id: int, change: SectionChange | SnippetChange,
                     undoes: str | None = None) -> None:
        url = page_edit.publish(change)
        history.record({**undo.entry_for(change), **({"undoes": undoes} if undoes else {})})
        if isinstance(change, SectionChange):
            joiner = "\n" if change.part == "list" else "\n\n"
            text = (f"✅ Published! {TITLES[change.anchor]} updated.\n\n"
                    + joiner.join(change.new) + f"\n\n{url}#{change.anchor}")
        else:
            text = f"✅ Published!\n{change.summary}\n\n{url}"
        self.edit(chat_id, message_id, text)
        log.info("Page change published%s", " (undo)" if undoes else "")

    def publish_image(self, chat_id: int, message_id: int, data: dict) -> None:
        page = page_edit.get_page()
        old_featured = page_edit_featured(page["id"])
        media = image_edit.upload(data["data"], data["alt"])
        change = image_edit.build_change(page["raw"], media["id"], media["url"], data["alt"],
                                         old_featured)
        self.publish_page(chat_id, message_id, change)

    def publish_undo(self, chat_id: int, message_id: int, entry: dict) -> None:
        if history.last_undoable() != entry:
            raise PageEditError("The history changed after the preview. Send /undo again.")
        how, change = undo.reverse(entry)
        if how == "color":
            target, color = change
            self.publish_color(chat_id, message_id, target, color, undoes=entry["id"])
        else:
            self.publish_page(chat_id, message_id, change, undoes=entry["id"])

    def download_file(self, file_id: str) -> bytes:
        raise NotImplementedError   # provided by TelegramBot


def page_edit_featured(page_id: int) -> int | None:
    """The page's current featured image id (so /undo can put it back)."""
    with page_edit._client() as c:
        r = c.get(f"/pages/{page_id}", params={"context": "edit", "_fields": "featured_media"})
        r.raise_for_status()
        return r.json().get("featured_media") or None
