"""/menu: change prices, add, remove and edit dishes (our "Menu Item" blocks).

Every change is an exact text swap on the page (page_edit.SnippetChange), so it can be
checked before saving and reversed by /undo.
"""
import difflib
import html
import re
from dataclasses import dataclass

from .page_edit import COLUMNS_RE, PageEditError, SnippetChange

ITEM_RE = re.compile(r"<!-- wp:olive/menu-item -->.*?<!-- /wp:olive/menu-item -->", re.S)
H3_RE = re.compile(r'<!-- wp:heading \{"level":3\} -->\s*<h3[^>]*>(.*?)</h3>\s*<!-- /wp:heading -->',
                   re.S)
PRICE_PART = r"€?\s*\d{1,4}(?:[.,]\d{1,2})?\s*€?"
PRICE_RE = re.compile(rf"^\s*{PRICE_PART}(?:\s*/\s*{PRICE_PART})?\s*$")
TAGS_RE = re.compile(r"^[A-Za-z]{1,3}(?:\s*,\s*[A-Za-z]{1,3}){0,4}$")


@dataclass
class Dish:
    category: str
    name: str
    price: str
    description: str
    tags: str
    block: str          # the exact block on the page
    prev: str           # the exact block right before it (dish or category heading)
    with_prev: str      # prev + whitespace + block, exactly as on the page

    def line(self) -> str:
        return " | ".join([self.name, self.description, self.price] + ([self.tags] if self.tags else []))


@dataclass
class Menu:
    categories: dict[str, str]   # name -> the exact heading block
    dishes: list[Dish]

    def in_category(self, category: str) -> list[Dish]:
        return [d for d in self.dishes if d.category == category]


def _field(block: str, cls: str) -> str:
    m = re.search(rf'class="olive-menu-item__{cls}"[^>]*>(.*?)</', block, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def parse_menu(raw: str) -> Menu:
    heading = re.search(r'<!-- wp:heading \{[^}]*"anchor":"menu"[^}]*\} -->.*?<!-- /wp:heading -->',
                        raw, re.S)
    cols = COLUMNS_RE.match(raw, heading.end()) if heading else None
    if not cols:
        raise PageEditError("I can't find the menu on the home page.")
    region = cols.group(0)
    blocks = sorted([(m.start(), m.end(), "h3", m) for m in H3_RE.finditer(region)]
                    + [(m.start(), m.end(), "item", m) for m in ITEM_RE.finditer(region)],
                    key=lambda b: b[0])
    menu = Menu(categories={}, dishes=[])
    category, prev = None, None
    for start, end, kind, m in blocks:
        if kind == "h3":
            category = html.unescape(m.group(1)).strip()
            menu.categories[category] = m.group(0)
        elif category and prev:
            block = m.group(0)
            menu.dishes.append(Dish(
                category=category, name=_field(block, "name"), price=_field(block, "price"),
                description=_field(block, "desc"), tags=_field(block, "tags"), block=block,
                prev=region[prev[0]:prev[1]], with_prev=region[prev[0]:end]))
        prev = (start, end)
    if not menu.dishes:
        raise PageEditError("I can't find any dishes on the menu.")
    return menu


def item_block(name: str, description: str, price: str, tags: str) -> str:
    """Must match the block's save() output (same as scripts/create_restaurant_site.py)."""
    e = html.escape
    parts = ['<div class="wp-block-olive-menu-item olive-menu-item"><div class="olive-menu-item__row">'
             f'<span class="olive-menu-item__name">{e(name)}</span>'
             '<span class="olive-menu-item__dots" aria-hidden="true"> · </span>'
             f'<span class="olive-menu-item__price">{e(price)}</span></div>']
    if description:
        parts.append(f'<p class="olive-menu-item__desc">{e(description)}</p>')
    if tags:
        parts.append(f'<p class="olive-menu-item__tags">{e(tags)}</p>')
    return "<!-- wp:olive/menu-item -->\n" + "".join(parts) + "</div>\n<!-- /wp:olive/menu-item -->"


def show(menu: Menu) -> str:
    lines = []
    for cat in menu.categories:
        lines.append(f"\n{cat.upper()}")
        for d in menu.in_category(cat):
            tags = f" ({d.tags})" if d.tags else ""
            lines.append(f"• {d.name}{tags} – {d.price}")
    return "\n".join(lines).strip()


# ------------------------------------------------------------------ parsing input
def normalize_price(text: str) -> str:
    """"9.5" / "9,50 €" / "€9.50" -> "9.50 €". "9 / 42" -> "9.00 € / 42.00 €"."""
    if not PRICE_RE.match(text):
        raise PageEditError("I couldn't read the price. Example: 9.50")
    parts = []
    for part in text.split("/"):
        value = float(re.sub(r"[^\d.,]", "", part).replace(",", "."))
        if not 0 < value < 10000:
            raise PageEditError("The price must be between 0 and 10000.")
        parts.append(f"{value:.2f} €")
    return " / ".join(parts)


def find_dish(menu: Menu, name: str) -> Dish:
    name = re.sub(r"\s+", " ", name).strip(" :,.-").lower()
    if not name:
        raise PageEditError("Which dish? Please write its name.")
    names = {d.name.lower(): d for d in menu.dishes}
    if name in names:
        return names[name]
    contains = [d for d in menu.dishes if name in d.name.lower()]
    if len(contains) == 1:
        return contains[0]
    if len(contains) > 1:
        raise PageEditError("More than one dish matches: " + ", ".join(d.name for d in contains)
                            + ". Please write the full name.")
    close = difflib.get_close_matches(name, names, n=1, cutoff=0.6)
    if close:
        return names[close[0]]
    raise PageEditError(f'I can\'t find a dish called "{name}". Send /menu to see the dishes.')


FILLER = re.compile(r"\b(change|set|make|update|the|price|prices|of|for|to|is|now|new|please|€)\b",
                    re.I)


def parse_price_change(menu: Menu, text: str) -> SnippetChange:
    """"Hummus 9.50" / "change the price of hummus to 9,50 €"."""
    m = re.search(rf"{PRICE_PART}(?:\s*/\s*{PRICE_PART})?\s*$", text.strip())
    if not m:
        raise PageEditError("Please send the dish and the new price, e.g.\nHummus 9.50")
    dish = find_dish(menu, FILLER.sub(" ", text[:m.start()]))
    price = normalize_price(m.group(0))
    if price == dish.price:
        raise PageEditError(f"{dish.name} already costs {price}.")
    new = item_block(dish.name, dish.description, price, dish.tags)
    return SnippetChange([(dish.block, new)], f"{dish.name}: {dish.price} → {price}")


def _split_line(text: str, with_category: bool) -> dict:
    parts = [p.strip() for p in text.strip().split("|")]
    first = 2 if with_category else 1
    idx = next((i for i in range(first, len(parts)) if PRICE_RE.match(parts[i])), None)
    if idx is None or idx > first + 1 or len(parts) > idx + 2:
        raise PageEditError("I couldn't read that line. " + (ADD_HELP if with_category else EDIT_HELP))
    before = parts[:idx]
    out = {"category": before[0] if with_category else None,
           "name": before[first - 1], "description": before[first] if len(before) > first else "",
           "price": normalize_price(parts[idx]),
           "tags": parts[idx + 1].upper().replace(" ", "") if len(parts) > idx + 1 else ""}
    out["tags"] = ", ".join(t for t in out["tags"].split(",") if t)
    if not 1 <= len(out["name"]) <= 80:
        raise PageEditError("The dish name must be 1–80 characters.")
    if len(out["description"]) > 200:
        raise PageEditError("The description is too long (max 200 characters).")
    if out["tags"] and not TAGS_RE.match(out["tags"]):
        raise PageEditError("Tags must be short codes like V, VG, GF.")
    return out


ADD_HELP = ("Send one line:\nCategory | Name | Description | Price | Tags\n\n"
            "Example:\nStarters | Lentil soup | With lemon and cumin | 7.50 | VG\n\n"
            "Description and tags are optional:\nDrinks | Ayran | 4")
EDIT_HELP = ("Send one line:\nName | Description | Price | Tags\n"
             "(copy the line above, change it, send it back)")


def parse_add(menu: Menu, text: str) -> SnippetChange:
    f = _split_line(text, with_category=True)
    cats = {c.lower(): c for c in menu.categories}
    match = difflib.get_close_matches(f["category"].lower(), cats, n=1, cutoff=0.6)
    if not match:
        raise PageEditError(f'There is no category "{f["category"]}". '
                            f'Categories: {", ".join(menu.categories)}.')
    category = cats[match[0]]
    if any(d.name.lower() == f["name"].lower() for d in menu.dishes):
        raise PageEditError(f'"{f["name"]}" is already on the menu. Use ✏️ Edit dish instead.')
    existing = menu.in_category(category)
    anchor = existing[-1].block if existing else menu.categories[category]
    new = item_block(f["name"], f["description"], f["price"], f["tags"])
    return SnippetChange([(anchor, anchor + "\n" + new)],
                         f"Add to {category}: {f['name']} – {f['price']}")


def parse_edit(menu: Menu, dish: Dish, text: str) -> SnippetChange:
    f = _split_line(text, with_category=False)
    if f["name"].lower() != dish.name.lower() and any(
            d.name.lower() == f["name"].lower() for d in menu.dishes):
        raise PageEditError(f'"{f["name"]}" is already on the menu.')
    new = item_block(f["name"], f["description"], f["price"], f["tags"])
    if new == dish.block:
        raise PageEditError("Nothing changed. Edit the line and send it back.")
    after = " | ".join([f["name"], f["description"], f["price"]] + ([f["tags"]] if f["tags"] else []))
    return SnippetChange([(dish.block, new)], f"Edit dish:\n{dish.line()}\n→ {after}")


def parse_remove(menu: Menu, text: str) -> SnippetChange:
    dish = find_dish(menu, text)
    return SnippetChange([(dish.with_prev, dish.prev)],
                         f"Remove from {dish.category}: {dish.name} – {dish.price}")
