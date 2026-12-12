"""/image: replace the big photo at the top of the home page (the first Cover block).

The photo is uploaded to the WordPress Media Library only after you press Approve.
The old photo stays in the library, so /undo can switch back to it.
"""
import html
import json
import re
from datetime import datetime

import httpx

from .page_edit import PageEditError, SnippetChange, _client

MAX_BYTES = 10 * 1024 * 1024
MIN_WIDTH = 1200    # smaller photos look blurry on a full-width banner
DEFAULT_ALT = "Photo of our restaurant"

COVER_RE = re.compile(r"<!-- wp:cover (\{.*?\}) -->\s*<div class=\"wp-block-cover[^\"]*\"[^>]*>.*?<img [^>]*/>",
                      re.S)


def image_type(data: bytes) -> tuple[str, str]:
    """Check the file really is a photo (by its first bytes). Returns (mime, extension)."""
    if len(data) > MAX_BYTES:
        raise PageEditError("The photo is too big (max 10 MB).")
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    raise PageEditError("Please send a JPG, PNG or WebP photo.")


def clean_alt(text: str | None) -> str:
    text = " ".join((text or "").split())[:200]
    return text or DEFAULT_ALT


def current_cover(raw: str) -> dict:
    m = COVER_RE.search(raw)
    if not m:
        raise PageEditError("I can't find the big photo (Cover block) on the home page.")
    attrs = json.loads(m.group(1))
    return {"snippet": m.group(0), "attrs_json": m.group(1), "attrs": attrs, "url": attrs.get("url", ""),
            "id": attrs.get("id"), "alt": attrs.get("alt", "")}


def upload(data: bytes, alt: str) -> dict:
    """Upload to the Media Library. Returns {"id", "url"}."""
    mime, ext = image_type(data)
    name = f"hero-{datetime.now():%Y%m%d-%H%M%S}.{ext}"
    with _client() as c:
        r = c.post("/media", content=data, headers={
            "Content-Type": mime, "Content-Disposition": f'attachment; filename="{name}"'})
        if r.status_code in (401, 403):
            raise PageEditError("WordPress refused the upload. The bot's user needs permission "
                                "to upload files (Editor or Administrator).")
        r.raise_for_status()
        media = r.json()
        c.post(f"/media/{media['id']}", json={"alt_text": alt})
    return {"id": media["id"], "url": media["source_url"]}


def build_change(raw: str, media_id: int, url: str, alt: str, old_featured: int | None) -> SnippetChange:
    cover = current_cover(raw)
    attrs = dict(cover["attrs"])          # same key order, so the block stays valid
    attrs.update(url=url, id=media_id, alt=alt)
    old_snippet = cover["snippet"]
    new_snippet = old_snippet.replace(
        cover["attrs_json"], json.dumps(attrs, ensure_ascii=False, separators=(",", ":")), 1)
    img_old = re.search(r"<img [^>]*/>", new_snippet).group(0)
    img_new = re.sub(r'src="[^"]*"', f'src="{html.escape(url)}"', img_old)
    img_new = re.sub(r"wp-image-\d+", f"wp-image-{media_id}", img_new)
    img_new = re.sub(r'alt="[^"]*"', f'alt="{html.escape(alt)}"', img_new)
    new_snippet = new_snippet.replace(img_old, img_new)
    return SnippetChange([(old_snippet, new_snippet)], "Top photo of the home page",
                         page_fields={"featured_media": media_id},
                         undo_fields={"featured_media": old_featured or 0})


def download_telegram_file(http: httpx.Client, api: str, file_api: str, file_id: str) -> bytes:
    """api = https://api.telegram.org/bot<token>, file_api = https://api.telegram.org/file/bot<token>"""
    info = http.post(f"{api}/getFile", json={"file_id": file_id}).json()
    if not info.get("ok"):
        raise PageEditError("Telegram could not give me the photo. Please send it again.")
    path = info["result"]["file_path"]
    r = http.get(f"{file_api}/{path}")
    r.raise_for_status()
    return r.content
