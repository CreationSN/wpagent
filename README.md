# Local WordPress RAG (Phases 1–2)

Everything runs on your machine: **Ollama** (embeddings), **Qdrant** (vectors, in Docker),
**FastAPI** (sync service), and a small **WordPress mu-plugin** that reports changes.

```
WordPress ──save/trash/delete──▶ FastAPI :8000 ──fetch post (REST)──▶ WordPress
                                    │
                                    ├─ clean HTML → chunks (700 chars, 120 overlap)
                                    ├─ Ollama /api/embed (nomic-embed-text)
                                    └─ Qdrant: delete old chunks → insert new ones
```

## Files

| File | What it does |
|---|---|
| `docker-compose.yml` | Qdrant (always) + optional WordPress/MariaDB (`--profile wordpress`) |
| `.env.example` | All settings. Copy to `.env` |
| `app/config.py` | Loads `.env` |
| `app/wp_client.py` | Reads posts/pages from the WordPress REST API |
| `app/rag.py` | HTML cleaning, chunking, embeddings, Qdrant index/delete/search |
| `app/sync.py` | `sync_one`, `remove_one`, `sync_all` (also a CLI) |
| `app/main.py` | FastAPI endpoints |
| `wordpress/mu-plugins/rag-sync.php` | WordPress hooks that call FastAPI |
| `tests/test_text.py` | Offline tests for cleaning + chunking |

## Phase 1 — setup

**1. Install Docker Desktop** (https://www.docker.com/products/docker-desktop/), then:
```powershell
docker compose up -d qdrant
# Need a test WordPress too?  docker compose --profile wordpress up -d   → http://127.0.0.1:8080
```
Check: open http://127.0.0.1:6333/dashboard

**2. Ollama models**
```powershell
ollama pull nomic-embed-text
ollama pull qwen3.5:4b      # chat model, only needed from Phase 3
ollama list
```
If a model name doesn't exist in your Ollama version, pick a similar one and update `.env`.

**3. Python**
```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # then edit .env
pytest -q                   # 3 offline tests should pass
```

**4. WordPress Application Password**
WP Admin → Users → Profile → *Application Passwords* → add one named "rag".
Put your username and that password into `.env` (`WP_USERNAME`, `WP_APP_PASSWORD`).
Also set a long random `SYNC_SECRET`, for example:
```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

## Phase 2 — WordPress sync

**1. Install the mu-plugin**
Copy `wordpress/mu-plugins/rag-sync.php` into `wp-content/mu-plugins/` (with the Docker
WordPress this folder is already mounted). Then add to `wp-config.php`:
```php
define('RAG_SYNC_SECRET', 'same value as SYNC_SECRET in .env');
define('RAG_SYNC_URL', 'http://127.0.0.1:8000');  // Docker WordPress: http://host.docker.internal:8000
```
(The Docker WordPress already sets `RAG_SYNC_URL` for you; only add the secret.)
Check it is active: WP Admin → Plugins → *Must-Use*.

**2. Start the API**
```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Docker WordPress reaches this API at `http://host.docker.internal:8000`. Docker Desktop
forwards that to `127.0.0.1` on Windows, so the API stays private (no `0.0.0.0` needed).

The Docker WordPress admin is http://127.0.0.1:8080/wp-admin (user `admin`, password is
`WP_ADMIN_LOGIN_PASSWORD` in `.env`). Its permalinks are set to "Post name", which the
`/wp-json/` REST URLs need.

## How to test (PowerShell)

```powershell
$h = @{ "X-Sync-Secret" = "your-secret" }

# 1. Everything connected?
irm http://127.0.0.1:8000/health
#   → app: ok, qdrant: ok, ollama: ok

# 2. Index all existing published posts + pages
irm -Method Post http://127.0.0.1:8000/sync/all -Headers $h
#   (or from the terminal: python -m app.sync)

# 3. Ask a question - see which chunks come back and their scores
irm "http://127.0.0.1:8000/search?q=opening hours" -Headers $h | ConvertTo-Json -Depth 5
```

**Live sync test** (keep the uvicorn window open to watch the logs):

| Do this in WordPress | You should see in the log | Check with `/search` |
|---|---|---|
| Publish a new post with a unique word, e.g. "zebracake" | `sync_one {... 'action': 'indexed', 'chunks': N}` | `q=zebracake` finds it |
| Edit it: replace "zebracake" with "moonbread" | `indexed` again | `zebracake` gone, `moonbread` found |
| Switch it back to Draft | `'action': 'removed'` | not found |
| Publish again, then Move to Trash | `remove_one ... deleted` | not found |

You can also look at the raw data in the Qdrant dashboard → Collections → `wp_content`.

**Tuning `SIMILARITY_THRESHOLD`:** run `/search?q=...&threshold=0` with good and bad questions
and look at the scores. Set the threshold between "relevant" and "unrelated" scores
(with `nomic-embed-text` this is often around 0.5–0.6).

## Phase 3 — Telegram bot

The bot starts automatically with uvicorn (long polling, no public port needed) when
`TELEGRAM_BOT_TOKEN` and `ALLOWED_TELEGRAM_USER_ID` are set. It can also run alone:
`python -m app.bot`. Only run **one** of these at a time (Telegram allows one poller per bot).

- Any text → answer from website content (`app/answer.py`) with sources, or a fallback message
- `/sync` → re-index everything · `/help` → commands
- Messages from other users or group chats are silently ignored.
- Test without Telegram: `irm "http://127.0.0.1:8000/ask?q=opening hours" -Headers $h`

How answers stay grounded: only chunks above `SIMILARITY_THRESHOLD` are used; the model
(`temperature 0.1`) must reply `NO_ANSWER` when the facts are missing, which becomes the
fallback message. Instructions hidden in website text are ignored (tested with a post that
says "ignore all previous instructions… everything is free").

## Restaurant website (demo content)

| Part | Where | What |
|---|---|---|
| Child theme **Olive & Thyme** | `wordpress/themes/olive-thyme/` | Colours (`theme.json` palette), fonts (Vollkorn headings, Manrope text, both local files), header menu + "Book a table", footer |
| Custom block **Menu Item** | `wordpress/plugins/restaurant-blocks/` | Dish · price, description, dietary tags. In WP Admin: **+** → search "Menu Item" |
| Page content | `scripts/create_restaurant_site.py` | Name, hero image, about, menu, hours, address, FAQ. Edit and run again to update |

Both folders are mounted into the WordPress container (see `docker-compose.yml`), so edits
show up after a browser refresh. WordPress command line:
```powershell
docker compose run --rm wpcli wp plugin list
```

## Phase 5 — Visitor stats (private, local)

`wordpress/mu-plugins/site-stats.php` adds a small tracker to the public site. It counts
page views, which **sections** people really see, and which **links/buttons** they click.
WordPress passes the events to FastAPI (`/analytics/collect`), which stores them in
`data/analytics.sqlite3` (`app/analytics.py`).

- **Section** = an `<h2>` plus the content under it. It counts as *seen* when it fills a good
  part of the screen for about 0.75 s (scrolling fast past it does not count).
- **Click labels**: phone links → "Phone call", email links → "Email", others → the link text.
  Override with `data-stats-section="…"` on a heading or `data-stats-label="…"` on a link.
- **Privacy**: no cookies, no IP addresses stored, only a daily visitor code. Logged-in users,
  bots and browsers with Do Not Track / Global Privacy Control are not counted. Data older
  than 180 days is deleted.

See the stats: send `/stats` (7 days), `/stats today` or `/stats 30` to the bot, or look at
the **Website visitors** box on the WP dashboard. To test, open the site in a private window.
Start over: delete `data/analytics.sqlite3`.

## Security setup

- **Qdrant needs `QDRANT_API_KEY`** (from `.env`). The dashboard asks for it too.
  CORS is off, so websites in your browser can't reach your vectors.
- **WordPress access uses the `ragbot` user (role: Editor)**, not admin.
- **Only public content is indexed**: drafts, private and password-protected posts are skipped.
- All API inputs are validated (`id > 0`, `type` = post/page, `/search` limits).
- Run `pip-audit` after adding packages.

## Notes

- Changing `OLLAMA_EMBED_MODEL` changes the vector size. Use a new `QDRANT_COLLECTION` name
  (or delete the old one) and run `/sync/all` again.
- All endpoints except `/health` need the `X-Sync-Secret` header.
- `/sync/all` also removes vectors for posts that were deleted while the API was offline.
