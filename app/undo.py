"""Turn published changes into history entries, and history entries back into changes (/undo)."""
from dataclasses import asdict

from .color_edit import HEX_RE, TARGETS
from .page_edit import PageEditError, SectionChange, SnippetChange

SECTION_TITLES = {"about": "About us", "hours": "Opening hours", "location": "Address",
                  "menu": "Menu notes", "reservations": "Reservations"}


def entry_for(change: SectionChange | SnippetChange) -> dict:
    if isinstance(change, SectionChange):
        return {"kind": "section", **asdict(change)}
    return {"kind": "snippet", "pairs": change.pairs, "summary": change.summary,
            "replace_all": change.replace_all, "page_fields": change.page_fields,
            "undo_fields": change.undo_fields}


def describe(entry: dict) -> str:
    kind = entry.get("kind")
    if kind == "color":
        label = TARGETS.get(entry.get("target"), entry.get("target"))
        return f"Color – {label}: {entry['new']['value']} → back to {entry['old']['value']}"
    if kind == "section":
        title = SECTION_TITLES.get(entry["anchor"], entry["anchor"])
        joiner = "\n" if entry.get("part") == "list" else "\n\n"
        return (f"{title} – back to:\n\n" + (joiner.join(entry["old"]) or "(empty)"))
    if kind == "snippet":
        return entry["summary"]
    return "Unknown change"


def reverse(entry: dict) -> tuple[str, object]:
    """Returns ("color", (target, hex)) or ("page", change)."""
    kind = entry.get("kind")
    if kind == "color":
        old = str((entry.get("old") or {}).get("value") or "").upper()
        if not HEX_RE.match(old) or entry.get("target") not in TARGETS:
            raise PageEditError("I can't undo this color change automatically.")
        return "color", (entry["target"], old)
    if kind == "section":
        return "page", SectionChange(anchor=entry["anchor"], page_id=entry["page_id"],
                                     old=entry["new"], new=entry["old"],
                                     part=entry.get("part", "text"))
    if kind == "snippet":
        change = SnippetChange(pairs=[tuple(p) for p in entry["pairs"]], summary=entry["summary"],
                               replace_all=entry.get("replace_all", False),
                               page_fields=entry.get("page_fields") or {},
                               undo_fields=entry.get("undo_fields") or {})
        return "page", change.reverse()
    raise PageEditError("I don't know how to undo this change.")
