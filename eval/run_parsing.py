"""Experiment 1: how well are edit requests understood?

Every test request runs in four modes:
  rules   - only the deterministic rules (no AI)
  llm     - only the local model (JSON-schema output), then the same validation
  hybrid  - rules first, the model only fills what the rules could not (first version)
  hybrid_fixed - the same with the refusal fix (gate + "none" option; what the bot does now)

Run from the project folder (Ollama must be running):
    .venv\\Scripts\\python -m eval.run_parsing                    # model from .env
    .venv\\Scripts\\python -m eval.run_parsing --models llama3.2 qwen2.5:3b

Writes eval/results/parsing-<model>.json and prints a summary table.
"""
import argparse
import colorsys
import json
import re
import statistics
import time
from pathlib import Path

import httpx

from app import color_edit, hours_edit, menu_edit
from app.config import settings
from app.page_edit import PageEditError

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

# The site's own palette (theme.json), so "olive", "terracotta", "cream" mean what the site means.
PALETTE = [{"name": "Cream", "color": "#FBF8F2"}, {"name": "Espresso", "color": "#2B2A24"},
           {"name": "Olive", "color": "#5B6B3A"}, {"name": "Terracotta", "color": "#B8603A"},
           {"name": "Sand", "color": "#EFE7DA"}, {"name": "Stone", "color": "#6F6A5F"}]

HOURS = ["Monday: Closed", "Tuesday – Thursday: 11:00 – 22:00", "Friday: 11:00 – 23:00",
         "Saturday: 12:00 – 23:00", "Sunday: 12:00 – 20:00"]

# Same dishes as scripts/create_restaurant_site.py
DISHES = {
    "Starters": [("Hummus", "8.50 €"), ("Grilled halloumi", "10.00 €"), ("Fried calamari", "12.00 €"),
                 ("Tomato and burrata salad", "13.00 €")],
    "Main courses": [("Lamb kofta", "24.00 €"), ("Grilled sea bass", "27.00 €"),
                     ("Chicken souvlaki plate", "21.00 €"), ("Mushroom and spinach orzo", "19.00 €"),
                     ("Falafel bowl", "18.00 €")],
    "Desserts": [("Baklava", "7.00 €"), ("Orange and olive oil cake", "8.00 €"),
                 ("Dark chocolate mousse", "8.00 €")],
    "Drinks": [("House red or white wine", "9.00 € / 42.00 €"), ("Homemade lemonade", "5.00 €"),
               ("Coffee or espresso", "3.50 €"), ("Fresh mint tea", "4.00 €")],
}
REJECT = "REJECT"
# hybrid = first version (model always asked, must answer); hybrid_fixed = with the refusal fix
MODES = ("rules", "llm", "hybrid", "hybrid_fixed")


def load(name: str) -> list[dict]:
    return [json.loads(line) for line in (HERE / "data" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]


def timed(fn):
    start = time.perf_counter()
    try:
        out = fn()
    except (color_edit.ParseError, hours_edit.HoursError, PageEditError):
        out = REJECT
    return out, time.perf_counter() - start


# ------------------------------------------------------------------ colour
def hsl(hex_color: str) -> tuple[float, float, float]:
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    return h * 360, s, lum


HUE_BINS = [(15, "red"), (40, "orange"), (70, "yellow"), (165, "green"), (195, "cyan"),
            (255, "blue"), (290, "purple"), (345, "pink"), (361, "red")]


def colour_category(hex_color: str) -> str:
    h, s, lum = hsl(hex_color)
    if lum > 0.88:
        return "white"          # includes cream and off-white
    if lum < 0.12:
        return "black"
    if s < 0.2:
        return "grey"           # includes charcoal
    if h < 45 and lum < 0.45 and (s < 0.6 or h >= 10):
        return "brown"          # dark, dull reds and oranges; maroon (pure dark red) stays red
    return next(name for limit, name in HUE_BINS if h < limit)


def same_colour(got: str, want: str) -> bool:
    """Named colours: same colour category and similar lightness (a model may pick #FF0000 for "red")."""
    return colour_category(got) == colour_category(want) and abs(hsl(got)[2] - hsl(want)[2]) <= 0.3


def colour_case(case: dict, mode: str):
    text = case["text"]
    if mode == "rules":
        fn = lambda: color_edit.parse(text, PALETTE, use_model=False)  # noqa: E731
    elif mode == "hybrid":          # first version: the model is always asked and must answer
        fn = lambda: color_edit.parse(text, PALETTE, refuse_unclear=False)  # noqa: E731
    elif mode == "hybrid_fixed":    # refusal fix: gate + "none" option (the bot's default now)
        fn = lambda: color_edit.parse(text, PALETTE)  # noqa: E731
    else:
        def fn():
            g = color_edit._ask_model(text, allow_none=False)
            c = str(g.get("color", "")).strip().upper()
            if g.get("target") not in color_edit.TARGETS or not color_edit.HEX_RE.match(c):
                return REJECT
            return color_edit.ColorChange(g["target"], c)
    out, secs = timed(fn)
    got = REJECT if out == REJECT else {"target": out.target, "color": out.color}
    if "target" not in case:
        ok = got == REJECT
    elif got == REJECT:
        ok = False
    elif case.get("exact"):
        ok = got["target"] == case["target"] and got["color"] == case["color"]
    else:
        ok = got["target"] == case["target"] and same_colour(got["color"], case["color"])
    return got, ok, secs


# ------------------------------------------------------------------ hours
def hours_case(case: dict, mode: str):
    text = case["text"]
    if mode == "rules":
        fn = lambda: hours_edit.parse_request(text, HOURS, use_model=False)  # noqa: E731
    elif mode == "hybrid":
        fn = lambda: hours_edit.parse_request(text, HOURS, refuse_unclear=False)  # noqa: E731
    elif mode == "hybrid_fixed":
        fn = lambda: hours_edit.parse_request(text, HOURS)  # noqa: E731
    else:
        def fn():
            guessed = [(hours_edit.parse_days(c.get("days", "")), hours_edit.parse_hours(str(c.get("hours", ""))))
                       for c in hours_edit._ask_model(text, HOURS, allow_none=False)]
            if not guessed or not all(d and h for d, h in guessed):
                return REJECT
            return guessed
    out, secs = timed(fn)
    got = REJECT if out == REJECT else hours_edit.apply(HOURS, out)
    if "expect" not in case:
        return got, got == REJECT, secs
    want = hours_edit.apply(HOURS, [([hours_edit.DAYS.index(d)], h) for d, h in case["expect"].items()])
    return got, got == want, secs


# ------------------------------------------------------------------ menu prices
def build_menu() -> menu_edit.Menu:
    raw_parts = ['<!-- wp:heading {"anchor":"menu"} -->\n<h2 id="menu">Menu</h2>\n<!-- /wp:heading -->\n\n'
                 '<!-- wp:columns {"align":"wide"} -->\n<div class="wp-block-columns">']
    for cat, dishes in DISHES.items():
        raw_parts.append(f'<!-- wp:heading {{"level":3}} -->\n<h3 class="wp-block-heading">{cat}</h3>\n'
                         "<!-- /wp:heading -->")
        raw_parts += [menu_edit.item_block(n, "", p, "") for n, p in dishes]
    raw_parts.append("</div>\n<!-- /wp:columns -->")
    return menu_edit.parse_menu("\n".join(raw_parts))


def llm_price(text: str, menu: menu_edit.Menu) -> tuple[str, str] | str:
    """LLM-only baseline for prices (the product uses rules only)."""
    names = [d.name for d in menu.dishes]
    # price as a number: with a string field Llama 3.2 returned malformed values such as "}9.50"
    schema = {"type": "object", "properties": {"dish": {"type": "string", "enum": names + ["none"]},
                                               "price": {"type": "number"}}, "required": ["dish", "price"]}
    system = ("You turn a restaurant menu price change into JSON. dish must be one of the dish names "
              "or 'none'. price is the new price as a number like 9.50. Reply with JSON only.")
    r = httpx.post(f"{settings.ollama_base_url}/api/chat", timeout=90, json={
        "model": settings.ollama_chat_model, "stream": False, "format": schema,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": text}],
        "options": {"temperature": 0, "num_ctx": 2048}})
    r.raise_for_status()
    data = json.loads(r.json()["message"]["content"])
    if data.get("dish") not in names:
        return REJECT
    return data["dish"], menu_edit.normalize_price(str(data.get("price", "")))


NUMBER_WORDS = (r"\d|\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
                r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty)\b")


def menu_case(case: dict, mode: str, menu: menu_edit.Menu):
    text = case["text"]

    def rules():
        change = menu_edit.parse_price_change(menu, text)
        name, _, rest = change.summary.partition(": ")
        return name, rest.split("→ ")[-1]

    if mode == "rules":
        fn = rules
    elif mode == "llm":
        fn = lambda: llm_price(text, menu)  # noqa: E731
    else:
        def fn():
            try:
                return rules()
            except PageEditError:
                # refusal fix: only ask the model if the request contains a number at all
                if mode == "hybrid_fixed" and not re.search(NUMBER_WORDS, text, re.I):
                    return REJECT
                return llm_price(text, menu)
    out, secs = timed(fn)
    got = out if out == REJECT else list(out)
    if "dish" not in case:
        return got, got == REJECT, secs
    return got, got == [case["dish"], case["price"]], secs


# ------------------------------------------------------------------ main
def run(model: str) -> dict:
    object.__setattr__(settings, "ollama_chat_model", model)   # settings is a frozen dataclass
    menu = build_menu()
    tasks = {"color": (load("color"), colour_case), "hours": (load("hours"), hours_case),
             "menu": (load("menu"), lambda c, m: menu_case(c, m, menu))}
    rows = []
    for task, (cases, fn) in tasks.items():
        for case in cases:
            for mode in MODES:
                got, ok, secs = fn(case, mode)
                rows.append({"task": task, "group": case["group"], "mode": mode, "text": case["text"],
                             "got": got, "ok": ok, "seconds": round(secs, 3)})
            print(f"{task:6} {case['group']:8} {case['text'][:48]:50}",
                  " ".join(f"{r['mode']}={'ok ' if r['ok'] else 'X  '}" for r in rows[-len(MODES):]))
    return {"model": model, "rows": rows}


def summary(result: dict) -> str:
    rows = result["rows"]
    modes = [m for m in MODES if any(r["mode"] == m for r in rows)]
    lines = [f"\nModel: {result['model']}", f"{'task':7}{'group':9}{'n':>4}  " + "".join(f"{m:>14}" for m in modes)]
    for task in ("color", "hours", "menu", "ALL"):
        for group in ("clear", "natural", "reject", "all"):
            sel = [r for r in rows if (task == "ALL" or r["task"] == task) and (group == "all" or r["group"] == group)]
            if not sel:
                continue
            n = len(sel) // len(modes)
            acc = {m: sum(r["ok"] for r in sel if r["mode"] == m) / n * 100 for m in modes}
            lines.append(f"{task:7}{group:9}{n:>4}  " + "".join(f"{acc[m]:>13.0f}%" for m in modes))
    for mode in modes:
        t = [r["seconds"] for r in rows if r["mode"] == mode]
        t.sort()
        lines.append(f"latency {mode:7} median {statistics.median(t):.2f}s  p90 {t[int(len(t) * 0.9) - 1]:.2f}s"
                     f"  max {t[-1]:.2f}s")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="*", default=[settings.ollama_chat_model])
    args = ap.parse_args()
    RESULTS.mkdir(exist_ok=True)
    for model in args.models:
        result = run(model)
        safe = re.sub(r"[^\w.-]", "_", model)
        (RESULTS / f"parsing-{safe}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                                     encoding="utf-8")
        print(summary(result))
