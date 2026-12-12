"""Telegram bot using long polling (getUpdates): no public port or tunnel needed.

Runs automatically inside the FastAPI app (see main.py), or alone with:
    python -m app.bot
"""
import logging
import threading
import time

import httpx

from . import analytics
from .answer import answer
from .bot_edits import EDIT_HELP, EditFlows
from .config import settings
from .page_edit import PageEditError
from .sync import sync_all

log = logging.getLogger("bot")

HELP = (
    "Ask me anything about the website and I'll answer from its content.\n\n"
    + EDIT_HELP + "\n\n"
    "Other:\n"
    "/stats - website visitors and clicks (last 7 days; or /stats today, /stats 30)\n"
    "/sync - re-index all published posts and pages\n"
    "/help - show this message\n\n"
    "Every website change shows a preview first. Nothing changes until you press Approve."
)


def stats_days(text: str) -> int:
    """'/stats' -> 7, '/stats today' -> 1, '/stats 30' -> 30 (max 365)."""
    arg = text.partition(" ")[2].strip().lower()
    if arg in ("today", "day", "1"):
        return 1
    if arg in ("week", ""):
        return 7
    if arg == "month":
        return 30
    digits = "".join(ch for ch in arg if ch.isdigit())
    return min(max(int(digits), 1), 365) if digits else 7


class TelegramError(Exception):
    pass


class TelegramBot(EditFlows):
    def __init__(self, token: str, allowed_user_id: int):
        self._token = token
        self._api = f"https://api.telegram.org/bot{token}"
        self._file_api = f"https://api.telegram.org/file/bot{token}"
        self.allowed_user_id = allowed_user_id
        self._http = httpx.Client(timeout=httpx.Timeout(10, read=45))
        self._stop = threading.Event()
        self.offset: int | None = None
        # Previews waiting for Approve/Cancel: token -> {"kind", "change", "expires"}
        self.pending: dict[str, dict] = {}
        # Edits waiting for the user's next text message: chat_id -> {"kind", ..., "expires"}
        self.waiting: dict[int, dict] = {}

    # ------------------------------------------------------------ helpers
    def redact(self, value: object) -> str:
        """The token is part of every URL; never let it reach the logs."""
        return str(value).replace(self._token, "<TOKEN>")

    def call(self, method: str, **params) -> object:
        r = self._http.post(f"{self._api}/{method}", json=params)
        data = r.json()
        if not data.get("ok"):
            raise TelegramError(f"{method}: {r.status_code} {data.get('description')}")
        return data["result"]

    def send(self, chat_id: int, text: str, buttons: list[list[dict]] | None = None) -> None:
        # Plain text (no parse_mode): website content can't break formatting.
        params = {"chat_id": chat_id, "text": text[:4096],
                  "link_preview_options": {"is_disabled": True}}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": buttons}
        self.call("sendMessage", **params)

    def edit(self, chat_id: int, message_id: int, text: str) -> None:
        """Replace a preview message's text and remove its buttons."""
        try:
            self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text[:4096])
        except TelegramError as e:  # e.g. message too old; then just send a new one
            log.info("editMessageText failed (%s); sending a new message", self.redact(e))
            self.send(chat_id, text)

    def remove_buttons(self, chat_id: int, message_id: int) -> None:
        try:
            self.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id)
        except TelegramError:
            pass

    def download_file(self, file_id: str) -> bytes:
        """Download a photo the user sent (max 20 MB, a Telegram Bot API limit)."""
        try:
            path = self.call("getFile", file_id=file_id)["file_path"]
            r = self._http.get(f"{self._file_api}/{path}")
            r.raise_for_status()
            return r.content
        except (TelegramError, httpx.HTTPError) as e:
            log.warning("Photo download failed: %s", self.redact(e))
            raise PageEditError("I couldn't download the photo from Telegram. Please send it again.")

    def ack(self, callback_id: str, text: str = "") -> None:
        """Stop the button's loading spinner in Telegram."""
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text[:200])
        except Exception:  # noqa: BLE001 - cosmetic only
            pass

    def typing(self, chat_id: int) -> None:
        try:
            self.call("sendChatAction", chat_id=chat_id, action="typing")
        except Exception:  # noqa: BLE001 - cosmetic only
            pass

    # ------------------------------------------------------------ logic
    def is_allowed(self, message: dict) -> bool:
        user_id = (message.get("from") or {}).get("id")
        chat_type = (message.get("chat") or {}).get("type")
        return bool(self.allowed_user_id) and user_id == self.allowed_user_id and chat_type == "private"

    def handle_update(self, update: dict) -> None:
        if update.get("callback_query"):
            self.handle_button(update["callback_query"])
            return
        message = update.get("message")
        if not message:
            return
        if not self.is_allowed(message):
            # Silent: strangers get no reply and learn nothing about the bot.
            log.warning("Ignored message from unauthorized user %s",
                        (message.get("from") or {}).get("id"))
            return
        text = (message.get("text") or "").strip()
        chat_id = message["chat"]["id"]
        waiting = self.waiting.pop(chat_id, None)   # any command also ends a waiting edit
        if waiting and waiting["expires"] < time.monotonic():
            waiting = None
        if message.get("photo") or message.get("document"):
            self.handle_photo(chat_id, message, waiting)
            return
        if not text:
            if waiting:
                self.waiting[chat_id] = waiting
            self.send(chat_id, "Please send a text message.")
            return

        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if waiting and not command:
            self.continue_edit(chat_id, waiting, text)
            return

        if command == "/cancel":
            self.send(chat_id, "Cancelled. Nothing was changed on the website." if waiting
                      else "There is nothing to cancel.")
        elif command in ("/start", "/help"):
            self.send(chat_id, HELP)
        elif command == "/sync":
            self.send(chat_id, "Syncing all published posts and pages…")
            r = sync_all()
            msg = f"Done. Indexed {r['posts_indexed']} items ({r['chunks']} chunks)."
            if r["stale_removed"]:
                msg += f"\nRemoved old items: {', '.join(map(str, r['stale_removed']))}"
            if r["errors"]:
                msg += f"\nErrors: {len(r['errors'])} (see server log)"
            self.send(chat_id, msg)
        elif command == "/stats":
            self.send(chat_id, analytics.format_summary(analytics.summary(stats_days(text))))
        elif self.handle_edit_command(chat_id, command, text.partition(" ")[2]):
            pass
        elif command:
            self.send(chat_id, "Unknown command.\n\n" + HELP)
        else:
            self.typing(chat_id)
            result = answer(text)
            log.info("Answered (fallback=%s, sources=%s)", result["used_fallback"],
                     [s["wp_post_id"] for s in result["sources"]])
            self.send(chat_id, result["reply"])

    # ------------------------------------------------------------ loop
    def run(self) -> None:
        if not self.allowed_user_id:
            log.error("ALLOWED_TELEGRAM_USER_ID is not set; bot not started.")
            return
        log.info("Telegram bot started (long polling)")
        try:   # the menu Telegram shows when you type "/"
            self.call("setMyCommands", commands=[
                {"command": c, "description": d} for c, d in [
                    ("about", "Edit the About us text"), ("hours", "Change opening hours"),
                    ("address", "Change address, phone, email"), ("menu", "Prices and dishes"),
                    ("reservations", "Edit the booking text"), ("faq", "Edit the FAQ questions"),
                    ("color", "Change website colors"),
                    ("image", "Change the top photo"), ("undo", "Undo the last change"),
                    ("stats", "Visitors and clicks"), ("cancel", "Stop the current edit"),
                    ("sync", "Re-index the website"),
                    ("help", "Show all commands")]])
        except Exception as e:  # noqa: BLE001 - nice to have only
            log.info("setMyCommands failed: %s", self.redact(e))
        backoff = 1
        while not self._stop.is_set():
            try:
                updates = self.call("getUpdates", offset=self.offset, timeout=30,
                                    allowed_updates=["message", "callback_query"])
                backoff = 1
            except Exception as e:  # noqa: BLE001
                log.warning("getUpdates failed: %s (retry in %ss)", self.redact(e), backoff)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, 60)
                continue
            for update in updates:
                # Move the offset first, so one bad message can't block the bot forever.
                self.offset = update["update_id"] + 1
                try:
                    self.handle_update(update)
                except Exception as e:  # noqa: BLE001
                    log.error("Failed to handle update: %s: %s", type(e).__name__, self.redact(e))
                    cq = update.get("callback_query") or {}
                    message = update.get("message") or {**(cq.get("message") or {}),
                                                         "from": cq.get("from")}
                    chat_id = (message.get("chat") or {}).get("id")
                    if chat_id and self.is_allowed(message):
                        try:
                            self.send(chat_id, "Sorry, something went wrong. Please try again.")
                        except Exception:  # noqa: BLE001
                            pass

    def stop(self) -> None:
        self._stop.set()


def start_in_thread() -> TelegramBot | None:
    if not settings.telegram_bot_token:
        log.info("TELEGRAM_BOT_TOKEN not set; Telegram bot disabled.")
        return None
    bot = TelegramBot(settings.telegram_bot_token, settings.allowed_telegram_user_id)
    threading.Thread(target=bot.run, name="telegram-bot", daemon=True).start()
    return bot


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    TelegramBot(settings.telegram_bot_token, settings.allowed_telegram_user_id).run()
