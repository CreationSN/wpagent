"""FastAPI app. Phase 2: sync endpoints + a search endpoint for testing.

Start:  uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Path, Query
from pydantic import BaseModel, Field

from . import analytics, bot, rag
from .answer import answer
from .config import settings
from .sync import remove_one, sync_all, sync_one

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx logs full URLs at INFO, and Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    telegram = bot.start_in_thread()
    yield
    if telegram:
        telegram.stop()


app = FastAPI(title="Local WordPress RAG", version="0.3.0", lifespan=lifespan)


def _secret_is_weak(value: str) -> bool:
    return len(value) < 24 or "change-me" in value


def require_secret(x_sync_secret: str = Header(default="", max_length=256)) -> None:
    """Only WordPress (or you) with the shared secret may trigger syncs."""
    if _secret_is_weak(settings.sync_secret):
        raise HTTPException(500, "SYNC_SECRET in .env is missing or too weak (min 24 chars)")
    if not secrets.compare_digest(x_sync_secret.encode(), settings.sync_secret.encode()):
        raise HTTPException(401, "Invalid X-Sync-Secret")


class AnalyticsEvent(BaseModel):
    type: Literal["pageview", "section", "click"]
    path: str = Field("", max_length=300)
    section: str = Field("", max_length=200)
    label: str = Field("", max_length=200)
    referrer: str = Field("", max_length=200)


class CollectRequest(BaseModel):
    visitor: str = Field(min_length=8, max_length=64)
    device: Literal["mobile", "desktop"] = "desktop"
    events: list[AnalyticsEvent] = Field(max_length=50)


class SyncRequest(BaseModel):
    id: int = Field(gt=0)
    type: Literal["post", "page"] | None = None  # optional, saves one REST call


@app.get("/")
def home():
    return {
        "app": "Local WordPress RAG",
        "status": "running",
        "links": {
            "health": "http://127.0.0.1:8000/health",
            "api_docs": "http://127.0.0.1:8000/docs",
            "wordpress": settings.wp_base_url + "/wp-admin",
        },
    }


@app.get("/health")
def health():
    return {"app": "ok", **rag.health()}


@app.post("/sync/post", dependencies=[Depends(require_secret)], status_code=202)
def sync_post(req: SyncRequest, background: BackgroundTasks):
    # Answer WordPress immediately; do the slow embedding work afterwards.
    background.add_task(sync_one, req.id, req.type)
    return {"queued": req.id}


@app.delete("/sync/post/{post_id}", dependencies=[Depends(require_secret)])
def delete_post(post_id: int = Path(gt=0)):
    return remove_one(post_id)


@app.post("/sync/all", dependencies=[Depends(require_secret)])
def sync_everything():
    return sync_all()


@app.get("/search", dependencies=[Depends(require_secret)])
def search(
    q: str = Query(min_length=1, max_length=500),
    limit: int = Query(5, ge=1, le=20),
    threshold: float | None = Query(None, ge=0, le=1),
):
    """Debug helper: see which chunks a question would retrieve (no LLM involved)."""
    hits = rag.search(q, limit=limit, threshold=threshold)
    return {"query": q, "threshold": settings.similarity_threshold if threshold is None else threshold,
            "hits": hits}


@app.get("/ask", dependencies=[Depends(require_secret)])
def ask(q: str = Query(min_length=1, max_length=1000)):
    """Same answer the Telegram bot would give (handy for testing)."""
    return answer(q)


@app.post("/analytics/collect", dependencies=[Depends(require_secret)])
def analytics_collect(req: CollectRequest):
    """Called by WordPress (site-stats.php), never directly by browsers."""
    stored = analytics.record(req.visitor, req.device, [e.model_dump() for e in req.events])
    return {"stored": stored}


@app.get("/analytics/summary", dependencies=[Depends(require_secret)])
def analytics_summary(days: int = Query(7, ge=1, le=365)):
    return analytics.summary(days)
