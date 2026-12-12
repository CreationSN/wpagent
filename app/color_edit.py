"""/color command: turn a sentence into one safe, validated change.

    "/color make the button red"  ->  ColorChange(target="button", color="#D32F2F")

Simple rules run first (fast and predictable). Only if they can't find the part of the
site or the color do we ask the local model, and its answer is checked against the same
fixed list. The model never writes anything to WordPress itself.
"""
import json
import logging
import re
from dataclasses import dataclass

import httpx

from .config import settings

log = logging.getLogger("color")

HEX_RE = re.compile(r"^#[0-9A-F]{6}$")

# Parts of the site the bot may recolor (must match site-edits.php).
TARGETS = {
    "button": "Button background",
    "button_text": "Button text",
    "button_hover": "Button hover",
    "link": "Links",
    "heading": "Headings",
    "background": "Page background",
    "text": "Body text",
}

# Text color shown on top of each target, for the "hard to read" warning.
CONTRAST_PAIRS = {
    "button": "button_text", "button_text": "button", "button_hover": "button_text",
    "link": "background", "heading": "background", "background": "text", "text": "background",
}

COLOR_NAMES = {
    "red": "#D32F2F", "dark red": "#8B1A1A", "light red": "#E57373", "burgundy": "#800020",
    "maroon": "#800000", "crimson": "#DC143C", "wine": "#722F37", "tomato": "#E5432D",
    "cream": "#FBF8F2",
    "pink": "#E91E63", "light pink": "#F8BBD0", "hot pink": "#FF69B4", "rose": "#C2185B",
    "magenta": "#D81B60",
    "orange": "#EF6C00", "dark orange": "#E65100", "light orange": "#FFB74D",
    "coral": "#FF7F50", "peach": "#FFCBA4", "salmon": "#FA8072",
    "yellow": "#FBC02D", "light yellow": "#FFF59D", "gold": "#C9A227", "mustard": "#D4A017",
    "beige": "#F5F0E1", "ivory": "#FFFFF0",
    "brown": "#6D4C41", "dark brown": "#3E2723", "light brown": "#A1887F", "tan": "#D2B48C",
    "chocolate": "#5D4037", "coffee": "#4B3621",
    "green": "#2E7D32", "dark green": "#1B5E20", "light green": "#81C784", "forest green": "#228B22",
    "sage": "#9CAF88", "mint": "#A8E6CF", "lime": "#7CB342", "emerald": "#2E8B57",
    "teal": "#00796B", "turquoise": "#40E0D0", "cyan": "#00ACC1",
    "blue": "#1565C0", "dark blue": "#0D47A1", "light blue": "#64B5F6", "sky blue": "#87CEEB",
    "navy": "#1A237E", "navy blue": "#1A237E", "royal blue": "#4169E1",
    "purple": "#6A1B9A", "dark purple": "#4A148C", "violet": "#8E24AA", "lavender": "#B39DDB",
    "lilac": "#C8A2C8", "plum": "#8E4585",
    "black": "#000000", "white": "#FFFFFF", "off white": "#FAF9F6",
    "gray": "#757575", "dark gray": "#424242", "light gray": "#E0E0E0",
    "grey": "#757575", "dark grey": "#424242", "light grey": "#E0E0E0",
    "silver": "#BDBDBD", "charcoal": "#36454F",
}

USAGE = (
    "Change a website color. Examples:\n"
    "/color make the buttons red\n"
    "/color button text white\n"
    "/color button hover #B8603A\n"
    "/color links dark blue\n"
    "/color headings terracotta\n"
    "/color page background cream\n"
    "/color body text charcoal\n\n"
    "Parts you can change: buttons, button text, button hover, links, headings, "
    "page background, body text."
)


@dataclass
class ColorChange:
    target: str
    color: str                 # "#RRGGBB"
    color_name: str | None = None


class ParseError(Exception):
    """The command is unclear; the message tells the user what to send instead."""


# ------------------------------------------------------------------ parsing
def _has(text: str, *words: str) -> bool:
    return any(re.search(rf"\b{w}", text) for w in words)


def find_target(text: str) -> str | None:
    t = text.lower()
    if _has(t, "hover") and not _has(t, "link"):
        return "button_hover"
    if _has(t, "button") and _has(t, "text", "font", "label", "writing", "letter"):
        return "button_text"
    if _has(t, "button", "btn"):
        return "button"
    if _has(t, "link"):
        return "link"
    if _has(t, "heading", "headline", "title", "h1", "h2", "h3"):
        return "heading"
    if _has(t, "background", "bg"):
        return "background"
    if _has(t, "text", "font", "body", "paragraph", "writing"):
        return "text"
    return None


def _color_names(palette: list[dict]) -> dict[str, str]:
    names = dict(COLOR_NAMES)
    for p in palette:  # the site's own palette names ("Olive", "Terracotta") win
        if p.get("name") and HEX_RE.match(str(p.get("color", "")).upper()):
            names[p["name"].lower()] = p["color"].upper()
    return names


def find_color(text: str, palette: list[dict] | None = None) -> tuple[str, str | None] | None:
    """Return (hex, name) of the LAST color mentioned ("from olive to red" -> red)."""
    t = text.lower()
    found: list[tuple[int, int, str, str | None]] = []  # start, end, hex, name
    for m in re.finditer(r"#([0-9a-f]{6}|[0-9a-f]{3})\b", t):
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        found.append((m.start(), m.end(), "#" + h.upper(), None))
    names = _color_names(palette or [])
    for name in sorted(names, key=len, reverse=True):   # "dark red" before "red"
        for m in re.finditer(rf"\b{re.escape(name)}\b", t):
            if not any(m.start() < e and s < m.end() for s, e, *_ in found):
                found.append((m.start(), m.end(), names[name], name))
    if not found:
        return None
    _, _, hex_value, name = max(found)
    return hex_value, name


def _ask_model(text: str, allow_none: bool = True) -> dict:
    """Ask the local model to fill in what the rules could not find.

    allow_none=True (the refusal fix): the model may answer "none" instead of being forced
    to pick a target and a colour. Without it, a small model turns nonsense such as
    "make it nicer" into a confident action (see eval/ and the paper).
    """
    targets = list(TARGETS) + (["none"] if allow_none else [])
    schema = {
        "type": "object",
        "properties": {"target": {"type": "string", "enum": targets},
                       "color": {"type": "string"}},
        "required": ["target", "color"],
    }
    system = ("You turn a website color request into JSON. "
              f"target must be one of: {', '.join(targets)}. "
              "color must be a hex color like #D32F2F. Reply with JSON only.")
    if allow_none:
        system += (" If the request does not clearly name one of these parts of the website, set "
                   "target to none. If it does not clearly name a colour, set color to none. "
                   "Never guess.")
    try:
        r = httpx.post(f"{settings.ollama_base_url}/api/chat", timeout=60, json={
            "model": settings.ollama_chat_model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": text[:300]}],
            "stream": False, "format": schema,
            "options": {"temperature": 0, "num_ctx": 1024},
        })
        r.raise_for_status()
        data = json.loads(r.json()["message"]["content"])
        return data if isinstance(data, dict) else {}
    except Exception as e:  # noqa: BLE001 - the rules' answer (or a clear error) is enough
        log.warning("Model could not parse color request: %s", e)
        return {}


def parse(text: str, palette: list[dict] | None = None, use_model: bool = True,
          refuse_unclear: bool = True) -> ColorChange:
    """refuse_unclear=True is the refusal fix: the model is asked only when the rules found a
    part of the site OR a colour, and it may answer "none". False = the first version (paper)."""
    text = text.strip()
    if not text:
        raise ParseError(USAGE)
    target = find_target(text)
    color = find_color(text, palette)

    if refuse_unclear and target is None and color is None:
        raise ParseError("I couldn't find a part of the website or a colour in that.\n\n" + USAGE)

    if (target is None or color is None) and use_model:
        guess = _ask_model(text, allow_none=refuse_unclear)
        if target is None and guess.get("target") in TARGETS:
            target = guess["target"]
        g = str(guess.get("color", "")).strip().upper()
        if color is None and HEX_RE.match(g):
            color = (g, None)

    if target is None:
        raise ParseError("Which part of the website should change?\n\n" + USAGE)
    if color is None:
        raise ParseError("I couldn't understand the color. Use a color name (red, dark blue) "
                         "or a hex code like #D32F2F.\n\n" + USAGE)
    return ColorChange(target=target, color=color[0], color_name=color[1])


# ------------------------------------------------------------------ preview
def _luminance(hex_color: str) -> float:
    def channel(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _describe(value: str | None, name: str | None) -> str:
    if not value:
        return "theme default"
    return f"{name.title()} ({value})" if name else value


def preview_text(change: ColorChange, current: dict) -> str:
    """current = get_colors()["targets"]"""
    now = current.get(change.target, {})
    label = TARGETS[change.target]
    lines = [
        "🎨 Color change preview",
        "",
        f"Part: {label}",
        f"Now:  {_describe(now.get('value'), now.get('name'))}",
        f"New:  {_describe(change.color, change.color_name)}",
    ]
    if str(now.get("value", "")).upper() == change.color:
        lines += ["", "Note: this is already the current color."]

    other = current.get(CONTRAST_PAIRS[change.target], {}).get("value") or ""
    if HEX_RE.match(other.upper()):
        ratio = contrast(change.color, other.upper())
        if ratio < 3:
            other_label = TARGETS[CONTRAST_PAIRS[change.target]].lower()
            lines += ["", f"⚠️ Hard to read: contrast with the {other_label} ({other}) "
                          f"is only {ratio:.1f}:1 (aim for 4.5:1 or more)."]
    lines += ["", "This changes it on every page of the website."]
    return "\n".join(lines)
