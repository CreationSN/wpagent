"""Creates (or updates) a one-page demo restaurant website in WordPress.

Run:  .venv\\Scripts\\python scripts\\create_restaurant_site.py
Edit the data below (name, menu, prices, hours...) and run again to update the page.
The page is saved through the REST API, so the RAG sync hook indexes it automatically.
"""
import json
import sys
from html import escape
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402

# ------------------------------------------------------------------ content
NAME = "Olive & Thyme"
TAGLINE = "Mediterranean kitchen in the heart of Helsinki. Fresh, seasonal, made from scratch."
ADDRESS = "Rantakatu 12, 00100 Helsinki"
# Hero photo: Unsplash (free to use, https://unsplash.com/license). Replace the file to change it.
HERO_FILE = Path(__file__).resolve().parent / "assets" / "hero.jpg"
HERO_SLUG = "olive-thyme-hero"
HERO_ALT = "The warmly lit dining room of the restaurant with wooden tables and dark chairs"
PHONE = "+358 40 123 4567"
EMAIL = "hello@oliveandthyme.example"

ABOUT = [
    "Olive & Thyme is a family-run Mediterranean restaurant, open since 2015. "
    "We cook with olive oil, fresh herbs and seasonal Finnish vegetables, and we bake our pita bread every morning.",
    "The restaurant has 48 seats inside and a terrace with 24 seats, open from May to September.",
]

# (dish, short description, price, dietary tags) -> one "Menu Item" block each
MENU = {
    "Starters": [
        ("Hummus", "With warm pita bread and olive oil", "8.50 €", "V"),
        ("Grilled halloumi", "With honey and fresh thyme", "10.00 €", "V, GF"),
        ("Fried calamari", "With lemon aioli", "12.00 €", ""),
        ("Tomato and burrata salad", "Heirloom tomatoes, basil, olive oil", "13.00 €", "V, GF"),
    ],
    "Main courses": [
        ("Lamb kofta", "With bulgur and garlic yoghurt", "24.00 €", ""),
        ("Grilled sea bass", "With lemon potatoes and herb oil", "27.00 €", "GF"),
        ("Chicken souvlaki plate", "With tzatziki and fries", "21.00 €", ""),
        ("Mushroom and spinach orzo", "Creamy orzo with parmesan", "19.00 €", "V"),
        ("Falafel bowl", "With tahini and pickled vegetables", "18.00 €", "VG"),
    ],
    "Desserts": [
        ("Baklava", "With pistachio (contains nuts)", "7.00 €", "V"),
        ("Orange and olive oil cake", "With Greek yoghurt", "8.00 €", "V"),
        ("Dark chocolate mousse", "Made with coconut cream", "8.00 €", "VG, GF"),
    ],
    "Drinks": [
        ("House red or white wine", "Glass / bottle", "9.00 € / 42.00 €", ""),
        ("Homemade lemonade", "Lemon and mint", "5.00 €", ""),
        ("Coffee or espresso", "", "3.50 €", ""),
        ("Fresh mint tea", "", "4.00 €", ""),
    ],
}
MENU_NOTES = [
    "V = vegetarian, VG = vegan, GF = gluten-free.",
    "Lunch offer (Tuesday to Friday, 11:00–14:30): dish of the day for 13.90 €, including salad, bread and coffee.",
    "Kids' menu for children under 12: 9.50 € (chicken souvlaki or pasta, with a drink).",
]

HOURS = [
    ("Monday", "Closed"),
    ("Tuesday – Thursday", "11:00 – 22:00"),
    ("Friday", "11:00 – 23:00"),
    ("Saturday", "12:00 – 23:00"),
    ("Sunday", "12:00 – 20:00"),
]
HOURS_NOTES = [
    "The kitchen closes one hour before the restaurant closes.",
    "Holiday closures: we are closed on 24, 25 and 26 December and on 1 January.",
]

RESERVATIONS = [
    f"Book a table by phone at {PHONE} or by email at {EMAIL}. Walk-in guests are always welcome when tables are free.",
    "Groups of 8 or more people: we serve a shared set menu for 45 € per person. Please book at least 3 days in advance.",
    "Our private room seats 12 to 20 guests and is free to book for birthdays and company dinners.",
    "Please cancel group bookings at least 24 hours before. Late cancellations for groups cost 15 € per person.",
]

LOCATION = [
    f"Address: {ADDRESS}.",
    "We are a 5-minute walk from Helsinki Central Station. The nearest parking garage is 200 metres away.",
    "The restaurant is wheelchair accessible and has an accessible toilet.",
]

FAQ = [
    ("Do you have gluten-free and vegan food?",
     "Yes. Gluten-free (GF) and vegan (VG) dishes are marked on the menu. Please tell your waiter about any allergies."),
    ("Can I bring my dog?", "Dogs are welcome on the terrace, but not inside the restaurant."),
    ("Do you offer takeaway?", "Yes, all dishes are available for takeaway. Call us and your order will be ready in about 20 minutes."),
    ("Can I bring my own birthday cake?", "Yes. We charge a cake fee of 3 € per person, which includes plates and serving."),
    ("Which payment methods do you accept?", "We accept all major cards, mobile payments and cash. We also sell gift cards at the restaurant."),
    ("Do you have Wi-Fi?", "Yes, free Wi-Fi is available for all guests."),
]


# ------------------------------------------------------------------ block helpers
def _attrs(a: dict) -> str:
    return " " + json.dumps(a, ensure_ascii=False, separators=(",", ":")) if a else ""


def heading(text, level=2, anchor=None, center=False):
    a, cls, idattr = {}, "wp-block-heading", ""
    if level != 2:
        a["level"] = level
    if center:
        a["textAlign"] = "center"
        cls += " has-text-align-center"
    if anchor:
        a["anchor"] = anchor
        idattr = f' id="{anchor}"'
    return (f"<!-- wp:heading{_attrs(a)} -->\n<h{level} class=\"{cls}\"{idattr}>{escape(text)}</h{level}>\n"
            f"<!-- /wp:heading -->")


def para(html_text, center=False):
    if center:
        return (f'<!-- wp:paragraph {{"align":"center"}} -->\n<p class="has-text-align-center">{html_text}</p>\n'
                f"<!-- /wp:paragraph -->")
    return f"<!-- wp:paragraph -->\n<p>{html_text}</p>\n<!-- /wp:paragraph -->"


def bullet_list(items_html):
    lis = "".join(f"<!-- wp:list-item -->\n<li>{i}</li>\n<!-- /wp:list-item -->\n" for i in items_html)
    return f'<!-- wp:list -->\n<ul class="wp-block-list">{lis}</ul>\n<!-- /wp:list -->'


def separator():
    return ('<!-- wp:separator -->\n<hr class="wp-block-separator has-alpha-channel-opacity"/>\n'
            "<!-- /wp:separator -->")


def buttons(items):
    inner = "".join(
        f'<!-- wp:button -->\n<div class="wp-block-button"><a class="wp-block-button__link wp-element-button" '
        f'href="{href}">{escape(label)}</a></div>\n<!-- /wp:button -->\n'
        for label, href in items
    )
    return (f'<!-- wp:buttons {{"layout":{{"type":"flex","justifyContent":"center"}}}} -->\n'
            f'<div class="wp-block-buttons">{inner}</div>\n<!-- /wp:buttons -->')


def hero_cover(image_url, image_id, inner):
    """Full-width photo with a dark overlay and the text on top (core/cover block)."""
    a = {"url": image_url, "id": image_id, "alt": HERO_ALT, "dimRatio": 50,
         "overlayColor": "contrast", "isUserOverlayColor": True, "minHeight": 620,
         "align": "full", "layout": {"type": "constrained"}}
    return (f"<!-- wp:cover{_attrs(a)} -->\n"
            '<div class="wp-block-cover alignfull" style="min-height:620px">'
            '<span aria-hidden="true" class="wp-block-cover__background has-contrast-background-color '
            'has-background-dim"></span>'
            f'<img class="wp-block-cover__image-background wp-image-{image_id}" alt="{escape(HERO_ALT)}" '
            f'src="{image_url}" data-object-fit="cover"/>'
            f'<div class="wp-block-cover__inner-container">\n{inner}\n</div></div>\n<!-- /wp:cover -->')


def columns(*cols):
    inner = "".join(f'<!-- wp:column -->\n<div class="wp-block-column">\n{c}\n</div>\n<!-- /wp:column -->\n'
                    for c in cols)
    # "wide" = wider than the normal text column, so prices don't wrap.
    return (f'<!-- wp:columns {{"align":"wide"}} -->\n<div class="wp-block-columns alignwide">{inner}</div>\n'
            '<!-- /wp:columns -->')


def menu_item(name, description, price, tags):
    """Our custom block (wordpress/plugins/restaurant-blocks). Must match its save() output."""
    parts = [
        '<div class="wp-block-olive-menu-item olive-menu-item"><div class="olive-menu-item__row">'
        f'<span class="olive-menu-item__name">{escape(name)}</span>'
        '<span class="olive-menu-item__dots" aria-hidden="true"> · </span>'
        f'<span class="olive-menu-item__price">{escape(price)}</span></div>'
    ]
    if description:
        parts.append(f'<p class="olive-menu-item__desc">{escape(description)}</p>')
    if tags:
        parts.append(f'<p class="olive-menu-item__tags">{escape(tags)}</p>')
    return "<!-- wp:olive/menu-item -->\n" + "".join(parts) + "</div>\n<!-- /wp:olive/menu-item -->"


def menu_section(section):
    return "\n".join([heading(section, level=3), *[menu_item(*dish) for dish in MENU[section]]])


def build_page(image_url, image_id) -> str:
    sections = list(MENU)
    half = (len(sections) + 1) // 2
    blocks = [
        hero_cover(image_url, image_id, "\n".join([
            heading(NAME, level=1, center=True),
            para(escape(TAGLINE), center=True),
            buttons([("See the menu", "#menu"), ("Book a table", "#reservations")]),
        ])),
        # 1. Description
        heading("About us", anchor="about"),
        *[para(escape(t)) for t in ABOUT],
        separator(),
        # 2. Menu (two columns)
        heading("Menu", anchor="menu"),
        columns("\n".join(menu_section(s) for s in sections[:half]),
                "\n".join(menu_section(s) for s in sections[half:])),
        *[para(escape(n)) for n in MENU_NOTES],
        separator(),
        # 3. Opening hours + address side by side
        columns(
            "\n".join([heading("Opening hours", anchor="hours"),
                       bullet_list([f"<strong>{escape(d)}:</strong> {escape(h)}" for d, h in HOURS]),
                       *[para(escape(n)) for n in HOURS_NOTES]]),
            "\n".join([heading("Address", anchor="location"),
                       *[para(escape(t)) for t in LOCATION],
                       para(f'Phone: <a href="tel:{PHONE.replace(" ", "")}">{escape(PHONE)}</a><br>'
                            f'Email: <a href="mailto:{EMAIL}">{escape(EMAIL)}</a>')]),
        ),
        separator(),
        heading("Reservations", anchor="reservations"),
        *[para(escape(t)) for t in RESERVATIONS],
        buttons([("Call us", "tel:" + PHONE.replace(" ", "")), ("Email us", "mailto:" + EMAIL)]),
        separator(),
        heading("Frequently asked questions", anchor="faq"),
    ]
    for q, a in FAQ:
        blocks += [heading(q, level=3), para(escape(a))]
    return "\n\n".join(blocks)


# ------------------------------------------------------------------ publish
def upload_hero(wp: httpx.Client) -> tuple[str, int]:
    """Upload assets/hero.jpg once; reuse it on later runs."""
    found = wp.get("/media", params={"search": HERO_SLUG, "per_page": 1}).json()
    if found and found[0].get("slug") == HERO_SLUG:
        return found[0]["source_url"], found[0]["id"]
    r = wp.post("/media", content=HERO_FILE.read_bytes(),
                headers={"Content-Type": "image/jpeg",
                         "Content-Disposition": f'attachment; filename="{HERO_SLUG}.jpg"'})
    r.raise_for_status()
    media = r.json()
    wp.post(f"/media/{media['id']}", json={"alt_text": HERO_ALT, "title": NAME + " dining room"})
    print(f"Uploaded hero image {media['id']}: {media['source_url']}")
    return media["source_url"], media["id"]


def main():
    wp = httpx.Client(base_url=f"{settings.wp_base_url}/wp-json/wp/v2",
                      auth=(settings.wp_username, settings.wp_app_password), timeout=60)
    image_url, image_id = upload_hero(wp)
    existing = wp.get("/pages", params={"slug": "home", "status": "publish,draft"}).json()
    data = {"title": NAME, "slug": "home", "status": "publish", "template": "page-no-title",
            "featured_media": image_id, "content": build_page(image_url, image_id)}
    if existing:
        page = wp.post(f"/pages/{existing[0]['id']}", json=data)
    else:
        page = wp.post("/pages", json=data)
    page.raise_for_status()
    p = page.json()
    print(f"{'Updated' if existing else 'Created'} page {p['id']}: {p['link']}")
    return p["id"]


if __name__ == "__main__":
    main()
