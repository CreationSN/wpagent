"""Client for the site-edits mu-plugin (wordpress/mu-plugins/site-edits.php).

The plugin only allows a fixed list of color targets and #RRGGBB values, so the bot
can never write anything else into the site design.
"""
import httpx

from .config import settings


class StyleError(Exception):
    """A problem we can explain to the user in plain words."""


def _client() -> httpx.Client:
    if not (settings.wp_username and settings.wp_app_password):
        raise StyleError("WP_USERNAME / WP_APP_PASSWORD are not set in .env.")
    return httpx.Client(base_url=f"{settings.wp_base_url}/wp-json/site-edits/v1",
                        auth=(settings.wp_username, settings.wp_app_password),
                        timeout=20, follow_redirects=True)


def _check(r: httpx.Response) -> dict:
    if r.status_code == 404:
        raise StyleError("The site-edits plugin is missing in WordPress "
                         "(wordpress/mu-plugins/site-edits.php).")
    if r.status_code in (401, 403):
        raise StyleError("WordPress refused the change. The bot's WordPress user must be "
                         "an Editor or Administrator.")
    r.raise_for_status()
    return r.json()


def get_colors() -> dict:
    """{"targets": {key: {"label", "value", "name"}}, "palette": [{"name", "color"}]}"""
    with _client() as c:
        return _check(c.get("/colors"))


def set_color(target: str, color: str) -> dict:
    """Returns {"target", "label", "old": {"value", "name"}, "new": {"value"}}."""
    with _client() as c:
        return _check(c.post("/colors", json={"target": target, "color": color}))
