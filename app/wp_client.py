"""Small WordPress REST API client (read-only for Phase 2)."""
from typing import Iterator

import httpx

from .config import settings

FIELDS = "id,type,status,title,content,link,modified"
# REST route for each post type we index.
ROUTES = {"post": "posts", "page": "pages"}


def _client() -> httpx.Client:
    auth = None
    if settings.wp_username and settings.wp_app_password:
        auth = (settings.wp_username, settings.wp_app_password)
    # follow_redirects: some WP setups add a trailing slash or force https.
    return httpx.Client(base_url=f"{settings.wp_base_url}/wp-json/wp/v2", auth=auth,
                        timeout=30, follow_redirects=True)


def _normalize(item: dict) -> dict:
    return {
        "id": item["id"],
        "type": item.get("type", "post"),
        "status": item.get("status", "publish"),
        "title": (item.get("title") or {}).get("rendered", ""),
        "content": (item.get("content") or {}).get("rendered", ""),
        # True for password-protected posts. Never index these (see rag.index_post).
        "protected": bool((item.get("content") or {}).get("protected")),
        "link": item.get("link", ""),
        "modified": item.get("modified", ""),
    }


def get_item(post_id: int, post_type: str | None = None) -> dict | None:
    """Fetch one post or page by ID. Returns None if it does not exist.

    `context=edit` (needs the app password) lets us see drafts too, so we can
    tell "unpublished" apart from "deleted".
    """
    routes = [ROUTES[post_type]] if post_type in ROUTES else list(ROUTES.values())
    with _client() as c:
        for route in routes:
            params = {"_fields": FIELDS}
            if c.auth:
                params["context"] = "edit"
            r = c.get(f"/{route}/{post_id}", params=params)
            if r.status_code == 200:
                return _normalize(r.json())
            if r.status_code not in (401, 403, 404):
                r.raise_for_status()
    return None


def iter_published() -> Iterator[dict]:
    """Yield every published post and page (handles pagination)."""
    with _client() as c:
        for route in ROUTES.values():
            page = 1
            while True:
                r = c.get(
                    f"/{route}",
                    params={"status": "publish", "per_page": 100, "page": page, "_fields": FIELDS},
                )
                r.raise_for_status()
                for item in r.json():
                    yield _normalize(item)
                if page >= int(r.headers.get("X-WP-TotalPages", "1")):
                    break
                page += 1
