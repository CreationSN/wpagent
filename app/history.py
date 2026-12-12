"""Log of every published website change (data/edit_history.jsonl), used by /undo.

One JSON object per line. An undo is logged too, with "undoes": <id of the undone change>,
so the next /undo goes one step further back.
"""
import json
import logging
import secrets
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("history")

HISTORY_FILE = Path(__file__).resolve().parent.parent / "data" / "edit_history.jsonl"


def record(entry: dict) -> None:
    entry = {"id": secrets.token_hex(4),
             "time": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
    try:
        HISTORY_FILE.parent.mkdir(exist_ok=True)
        with HISTORY_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:
        log.warning("Could not write edit history: %s", e)


def load() -> list[dict]:
    try:
        lines = HISTORY_FILE.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("Skipping a broken line in %s", HISTORY_FILE.name)
    return out


def last_undoable() -> dict | None:
    entries = load()
    undone = {e["undoes"] for e in entries if e.get("undoes")}
    for e in reversed(entries):
        if not e.get("undoes") and e.get("id") not in undone:
            return e
    return None
