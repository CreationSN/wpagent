"""Read and change parts of the home page (About us, Opening hours, Address, Menu, photo).

Two kinds of change, both checked again just before saving:

* SectionChange - a heading with an anchor (id="about") + an optional list (opening hours)
  or columns block (menu) right after it + the paragraphs after that. We swap the list or
  the plain-text paragraphs. Paragraphs with links (e.g. "Phone: <a href=tel:..>") are
  "locked": they keep their place and their HTML.
* SnippetChange - replace exact pieces of the page (one menu item, the photo block, a phone
  number everywhere). If a piece is no longer there, nothing is saved.

Everything else on the page stays byte-for-byte the same. New text is always escaped, so it
is plain text, never HTML.
"""
import html
import re
from dataclasses import dataclass, field

import httpx
from bs4 import BeautifulSoup

from .config import settings

HOME_SLUG = "home"
MAX_CHARS = 3000

PARA_RE = re.compile(
    r"(\s*)(<!-- wp:paragraph(?: \{.*?\})? -->\s*<p[^>]*>(.*?)</p>\s*<!-- /wp:paragraph -->)", re.S)
LIST_RE = re.compile(r"(\s*)<!-- wp:list(?: \{.*?\})? -->\s*<ul[^>]*>(.*?)</ul>\s*<!-- /wp:list -->",
                     re.S)
COLUMNS_RE = re.compile(r"(\s*)<!-- wp:columns(?: \{.*?\})? -->.*?<!-- /wp:columns -->", re.S)
LI_RE = re.compile(r"<li[^>]*>(.*?)</li>", re.S)
LOCKED_RE = re.compile(r"^(Address|Phone|Email):", re.I)


class PageEditError(Exception):
    """A problem we can explain to the user in plain words."""


@dataclass
class Para:
    block: str      # the full paragraph block, exactly as on the page
    text: str       # plain text
    locked: bool    # True = has links or is the address line; never changed by text edits


@dataclass
class Section:
    page_id: int
    start: int                 # where the paragraphs start in the raw page content
    end: int                   # where they end
    paras: list[Para] = field(default_factory=list)
    items: list[str] | None = None   # list items as plain text ("Monday: Closed"), if a list exists
    list_start: int = 0
    list_end: int = 0
    sep: str = "\n\n"          # whitespace between blocks, kept as it was

    @property
    def paragraphs(self) -> list[str]:
        """The editable (unlocked) paragraphs, as plain text."""
        return [p.text for p in self.paras if not p.locked]


@dataclass
class SectionChange:
    anchor: str
    page_id: int
    old: list[str]
    new: list[str]
    part: str = "text"      # "text" = the editable paragraphs, "list" = the list items


@dataclass
class SnippetChange:
    pairs: list[tuple[str, str]]   # (exact old text, new text)
    summary: str                   # shown to the user, e.g. "Hummus: 8.50 € → 9.50 €"
    replace_all: bool = False      # False: each old text must be on the page exactly once
    page_fields: dict = field(default_factory=dict)   # e.g. {"featured_media": 31}
    undo_fields: dict = field(default_factory=dict)   # page_fields that /undo should set

    def reverse(self) -> "SnippetChange":
        return SnippetChange([(b, a) for a, b in reversed(self.pairs)], "Undo: " + self.summary,
                             self.replace_all, page_fields=self.undo_fields,
                             undo_fields=self.page_fields)


# ------------------------------------------------------------------ reading
def _client() -> httpx.Client:
    if not (settings.wp_username and settings.wp_app_password):
        raise PageEditError("WP_USERNAME / WP_APP_PASSWORD are not set in .env.")
    return httpx.Client(base_url=f"{settings.wp_base_url}/wp-json/wp/v2",
                        auth=(settings.wp_username, settings.wp_app_password),
                        timeout=60, follow_redirects=True)


def to_text(inner_html: str) -> str:
    inner_html = re.sub(r"<br\s*/?>", "\n", inner_html)
    return BeautifulSoup(inner_html, "html.parser").get_text().strip()


def find_section(raw: str, anchor: str, page_id: int = 0) -> Section:
    heading = re.search(
        rf'<!-- wp:heading \{{[^}}]*"anchor":"{re.escape(anchor)}"[^}}]*\}} -->.*?<!-- /wp:heading -->',
        raw, re.S)
    if not heading:
        raise PageEditError(f'I can\'t find the "{anchor}" section on the home page.')
    pos = heading.end()
    section = Section(page_id=page_id, start=pos, end=pos)
    if m := LIST_RE.match(raw, pos):
        section.items = [to_text(li) for li in LI_RE.findall(m.group(2))]
        section.list_start, section.list_end, section.sep = pos, m.end(), m.group(1) or "\n"
        pos = section.start = m.end()
    elif m := COLUMNS_RE.match(raw, pos):   # the menu: skip the dishes, the notes come after
        section.sep = m.group(1) or "\n"
        pos = section.start = m.end()
    first = True
    while m := PARA_RE.match(raw, pos):
        if first and section.items is None and pos == heading.end():
            section.sep = m.group(1) or "\n"
        first = False
        text = to_text(m.group(3))
        locked = "<a " in m.group(3) or bool(LOCKED_RE.match(text))
        section.paras.append(Para(block=m.group(2), text=text, locked=locked))
        pos = m.end()
    section.end = pos
    return section


def to_blocks(paragraphs: list[str], sep: str = "\n\n") -> str:
    return "".join(sep + para_block(p) for p in paragraphs)


def para_block(text: str) -> str:
    safe = html.escape(text, quote=False).replace("\n", "<br>")
    return f"<!-- wp:paragraph -->\n<p>{safe}</p>\n<!-- /wp:paragraph -->"


def rebuild_paragraphs(section: Section, new: list[str]) -> str:
    """New editable paragraphs go where the old ones were; locked ones stay around them."""
    editable = [i for i, p in enumerate(section.paras) if not p.locked]
    if editable:
        insert_at = editable[0]
    else:   # no editable text yet: before the first paragraph with links (contact line)
        insert_at = next((i for i, p in enumerate(section.paras) if "<a " in p.block),
                         len(section.paras))
    before = [p.block for p in section.paras[:insert_at] if p.locked]
    after = [p.block for p in section.paras[insert_at:] if p.locked]
    unchanged = {p.text: p.block for p in section.paras if not p.locked}   # keep their exact HTML
    middle = [unchanged.get(t) or para_block(t) for t in new]
    return "".join(section.sep + b for b in before + middle + after)


def to_list_block(items: list[str], sep: str = "\n") -> str:
    """"Monday: Closed" -> <li><strong>Monday:</strong> Closed</li> (the site's style)."""
    lis = ""
    for item in items:
        label, colon, value = item.partition(": ")
        if colon:
            inner = (f"<strong>{html.escape(label, quote=False)}:</strong> "
                     f"{html.escape(value, quote=False)}")
        else:
            inner = html.escape(item, quote=False)
        lis += f"<!-- wp:list-item -->\n<li>{inner}</li>\n<!-- /wp:list-item -->\n"
    return f'{sep}<!-- wp:list -->\n<ul class="wp-block-list">{lis}</ul>\n<!-- /wp:list -->'


def split_paragraphs(text: str) -> list[str]:
    """User text -> paragraphs (an empty line starts a new paragraph)."""
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise PageEditError("The text is empty. Please send the text you want on the website.")
    if len(text) > MAX_CHARS:
        raise PageEditError(f"That text is too long ({len(text)} characters, max {MAX_CHARS}).")
    return [re.sub(r"[ \t]*\n[ \t]*", "\n", p).strip()
            for p in re.split(r"\n\s*\n", text) if p.strip()]


def _home_page(c: httpx.Client) -> dict:
    r = c.get("/pages", params={"slug": HOME_SLUG, "context": "edit",
                                "_fields": "id,content,link,featured_media"})
    if r.status_code in (401, 403):
        raise PageEditError("WordPress refused access. The bot's user must be an Editor or Administrator.")
    r.raise_for_status()
    pages = r.json()
    if not pages:
        raise PageEditError("I can't find the home page.")
    return pages[0]


def get_page() -> dict:
    """{"id", "raw", "link"} of the home page."""
    with _client() as c:
        page = _home_page(c)
    return {"id": page["id"], "raw": page["content"]["raw"],
            "link": page.get("link") or settings.wp_base_url + "/"}


def get_section(anchor: str) -> Section:
    page = get_page()
    return find_section(page["raw"], anchor, page["id"])


# ------------------------------------------------------------------ writing
def _save(c: httpx.Client, page: dict, new_raw: str, fields: dict | None = None) -> str:
    r = c.post(f"/pages/{page['id']}", json={"content": new_raw, **(fields or {})})
    if r.status_code in (401, 403):
        raise PageEditError("WordPress refused the change.")
    r.raise_for_status()
    return page.get("link") or settings.wp_base_url + "/"


CHANGED_ELSEWHERE = ("This part of the page was changed by someone else after the preview. "
                     "Please start again so you see the latest version.")


def apply_snippets(raw: str, change: SnippetChange) -> str:
    found_any = False
    for old, new in change.pairs:
        count = raw.count(old) if old else 0
        if change.replace_all:
            # e.g. a phone number: "tel:+358..." may already be covered by an earlier pair
            found_any = found_any or count > 0
        elif count != 1:
            raise PageEditError(CHANGED_ELSEWHERE)
        raw = raw.replace(old, new)
    if change.replace_all and not found_any:
        raise PageEditError(CHANGED_ELSEWHERE)
    return raw


def apply_change(raw: str, change: SectionChange | SnippetChange) -> str:
    """The page content after the change (no saving). Raises if the page changed meanwhile."""
    if isinstance(change, SnippetChange):
        return apply_snippets(raw, change)
    section = find_section(raw, change.anchor)
    current = section.items if change.part == "list" else section.paragraphs
    if current != change.old:
        raise PageEditError(CHANGED_ELSEWHERE)
    if change.part == "list":
        return raw[:section.list_start] + to_list_block(change.new, section.sep) + raw[section.list_end:]
    return raw[:section.start] + rebuild_paragraphs(section, change.new) + raw[section.end:]


def publish(change: SectionChange | SnippetChange) -> str:
    """Save the change. Returns the page URL."""
    with _client() as c:
        page = _home_page(c)
        new_raw = apply_change(page["content"]["raw"], change)
        fields = change.page_fields if isinstance(change, SnippetChange) else None
        return _save(c, page, new_raw, fields)
