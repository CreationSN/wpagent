"""/address: change the street address, phone number or email.

The value is replaced EVERYWHERE on the home page: the Address section, the reservations
text and the "Call us" / "Email us" buttons (tel: and mailto: links).
"""
import html
import re

from .page_edit import PageEditError, SnippetChange, find_section

FIELDS = {"address": "Address", "phone": "Phone", "email": "Email"}

PHONE_RE = re.compile(r"^\+?[\d\s()./-]{6,25}$")
EMAIL_RE = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[A-Za-z]{2,}$")

EXAMPLES = {
    "address": "Send the new street address, e.g.\nRantakatu 14, 00100 Helsinki",
    "phone": "Send the new phone number, e.g.\n+358 40 765 4321",
    "email": "Send the new email address, e.g.\ninfo@oliveandthyme.fi",
}


def get_contact(raw: str) -> dict[str, str | None]:
    """Current values from the Address section."""
    section = find_section(raw, "location")
    out: dict[str, str | None] = {"address": None, "phone": None, "email": None}
    for p in section.paras:
        if p.text.lower().startswith("address:"):
            out["address"] = p.text.split(":", 1)[1].strip().rstrip(".")
        if m := re.search(r'href="tel:[^"]*">([^<]+)</a>', p.block):
            out["phone"] = html.unescape(m.group(1)).strip()
        if m := re.search(r'href="mailto:([^"]+)"', p.block):
            out["email"] = html.unescape(m.group(1)).strip()
    return out


def _tel(phone: str) -> str:
    return "tel:" + re.sub(r"[^\d+]", "", phone)


def validate(field: str, value: str) -> str:
    value = " ".join(value.split())   # one line, single spaces
    if field == "address":
        if not 5 <= len(value) <= 150 or re.search(r"[<>]", value):
            raise PageEditError("Please send a normal street address (5–150 characters).")
        return value.rstrip(".")
    if field == "phone":
        digits = re.sub(r"\D", "", value)
        if not PHONE_RE.match(value) or not 6 <= len(digits) <= 15:
            raise PageEditError("That doesn't look like a phone number. Example: +358 40 765 4321")
        return value
    if field == "email":
        if not EMAIL_RE.match(value) or len(value) > 100:
            raise PageEditError("That doesn't look like an email address. Example: info@example.com")
        return value.lower()
    raise PageEditError("Unknown field.")


def build_change(raw: str, field: str, new_value: str) -> tuple[SnippetChange, int]:
    """Returns (change, number of places on the page)."""
    old = get_contact(raw)[field]
    if not old:
        raise PageEditError(f"I can't find the current {FIELDS[field].lower()} on the page.")
    new = validate(field, new_value)
    if new == old:
        raise PageEditError(f"That is already the current {FIELDS[field].lower()}.")

    esc = lambda s: html.escape(s, quote=False)  # noqa: E731
    if field == "phone":
        candidates = [(_tel(old), _tel(new)), (esc(old), esc(new))]
    elif field == "email":
        candidates = [("mailto:" + old, "mailto:" + new), (esc(old), esc(new))]
    else:
        candidates = [(esc(old), esc(new))]

    pairs, places, current = [], 0, raw
    for a, b in candidates:
        if a in current:
            places += current.count(a)
            pairs.append((a, b))
            current = current.replace(a, b)
    summary = f"{FIELDS[field]}: {old} → {new}"
    return SnippetChange(pairs=pairs, summary=summary, replace_all=True), places
