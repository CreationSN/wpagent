"""Turns WordPress content into vectors in Qdrant, and searches them.

Flow for one post:  HTML -> sections (split at headings) -> overlapping chunks per
section -> Ollama embeddings -> delete old chunks for that post -> upsert new chunks.
"""
import html
import logging
import re
import uuid
import warnings

import httpx
from bs4 import BeautifulSoup, Comment
from qdrant_client import QdrantClient, models

from .config import settings

log = logging.getLogger("rag")

# Plain http is fine here: Qdrant is only on 127.0.0.1, the key never leaves this machine.
warnings.filterwarnings("ignore", message="Api key is used with an insecure connection")
_qdrant = QdrantClient(url=settings.qdrant_url, api_key=settings.qdrant_api_key or None,
                       https=settings.qdrant_url.startswith("https"), timeout=30)
_SHORTCODE = re.compile(r"\[/?[a-zA-Z][\w-]*(?:\s[^\]]*)?\]")
# Fixed namespace so the same post+chunk always gets the same point ID.
_NS = uuid.UUID("5b0f6a2e-3c1d-4b8e-9a51-7f2d4c6e8a10")


# ---------------------------------------------------------------- text prep
_BLOCK_TAGS = ["p", "div", "li", "ul", "ol", "table", "tr", "td", "th", "section", "article",
               "header", "footer", "blockquote", "pre", "figure", "figcaption", "dl", "dt", "dd",
               "hr", "main", "nav", "aside", "details", "summary"]
_HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
_MARK = "\x00H"  # marks heading lines internally; never appears in real text


def _structured_text(raw: str) -> str:
    """HTML -> text with one line per block. Inline tags (<strong>, <a>...) stay on the
    same line, so "<strong>Sea bass</strong> – 27 €" stays one line. Headings become
    marker lines so we can split the text into sections."""
    soup = BeautifulSoup(raw or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "iframe", "svg", "form"]):
        tag.decompose()
    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for h in soup.find_all(_HEADING_TAGS):
        title = " ".join(h.get_text(" ").split())
        h.replace_with(f"\n{_MARK}{h.name[1]} {title}\n" if title else "\n")
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    text = html.unescape(_SHORTCODE.sub(" ", soup.get_text("")))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()


def clean_html(raw: str) -> str:
    """Plain text: tags, scripts, comments (incl. Gutenberg markers) and shortcodes removed."""
    return re.sub(rf"{_MARK}\d ", "", _structured_text(raw))


def split_sections(raw: str) -> list[tuple[str, str]]:
    """Split HTML at its headings. Returns [(heading path, body text)], e.g.
    ("Menu > Main courses", "Grilled sea bass – 27.00 € ...")."""
    sections: list[tuple[str, str]] = []
    stack: list[tuple[int, str]] = []
    body: list[str] = []

    def flush():
        text = "\n".join(body).strip()
        if text:
            sections.append((" > ".join(t for _, t in stack), text))
        body.clear()

    for line in _structured_text(raw).split("\n"):
        if line.startswith(_MARK):
            flush()
            level, title = int(line[len(_MARK)]), line[len(_MARK) + 2:]
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
        else:
            body.append(line)
    flush()
    return sections


def chunk_text(text: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    """Split text into ~`size`-char chunks that overlap by ~`overlap` chars.

    Tries to cut at a sentence or line end, then at a space, never mid-word.
    """
    size = size or settings.chunk_size
    overlap = overlap or settings.chunk_overlap
    text = text.strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks, start = [], 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind(". "), window.rfind("? "), window.rfind("! "), window.rfind("\n"))
            if cut < size // 2:
                cut = window.rfind(" ")
            if cut >= size // 2:
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        next_start = max(end - overlap, start + 1)
        space = text.find(" ", next_start)  # start the next chunk on a word
        start = space + 1 if 0 <= space < end else next_start
    return chunks


# ---------------------------------------------------------------- embeddings
def _prefix(kind: str) -> str:
    # nomic-embed-text is trained with these task prefixes; other models don't need them.
    if "nomic" in settings.ollama_embed_model:
        return "search_document: " if kind == "doc" else "search_query: "
    return ""


def embed(texts: list[str], kind: str = "doc") -> list[list[float]]:
    p = _prefix(kind)
    r = httpx.post(
        f"{settings.ollama_base_url}/api/embed",
        json={"model": settings.ollama_embed_model, "input": [p + t for t in texts]},
        timeout=120,
    )
    r.raise_for_status()
    return r.json()["embeddings"]


# ---------------------------------------------------------------- qdrant
def ensure_collection(vector_size: int) -> None:
    name = settings.qdrant_collection
    if _qdrant.collection_exists(name):
        existing = _qdrant.get_collection(name).config.params.vectors.size
        if existing != vector_size:
            raise RuntimeError(
                f"Collection '{name}' has vector size {existing}, but model "
                f"'{settings.ollama_embed_model}' gives {vector_size}. Use a new "
                f"QDRANT_COLLECTION name or delete the old collection."
            )
        return
    _qdrant.create_collection(
        name, vectors_config=models.VectorParams(size=vector_size, distance=models.Distance.COSINE)
    )
    _qdrant.create_payload_index(name, "wp_post_id", models.PayloadSchemaType.INTEGER)
    log.info("Created Qdrant collection %s (dim=%s)", name, vector_size)


def _post_filter(post_id: int) -> models.Filter:
    return models.Filter(
        must=[models.FieldCondition(key="wp_post_id", match=models.MatchValue(value=post_id))]
    )


def delete_post(post_id: int) -> None:
    if not _qdrant.collection_exists(settings.qdrant_collection):
        return
    _qdrant.delete(
        settings.qdrant_collection,
        points_selector=models.FilterSelector(filter=_post_filter(post_id)),
        wait=True,
    )


def index_post(item: dict) -> int:
    """(Re)index one post/page. Returns how many chunks were stored.

    Old chunks are always removed first, so edits never leave stale text behind.
    Anything that is not public (draft, private, password-protected) is only removed.
    """
    post_id = int(item["id"])
    if item.get("status") != "publish" or item.get("protected"):
        delete_post(post_id)
        return 0

    title = clean_html(item.get("title", ""))
    # Chunk each section on its own, so one chunk never mixes e.g. "Drinks" and
    # "Opening hours". The heading path is kept in the chunk text, so both the
    # search and the LLM know which part of the page it comes from.
    chunks: list[tuple[str, str]] = []  # (section path, text shown to the LLM)
    for section, body in split_sections(item.get("content", "")):
        for piece in chunk_text(body):
            chunks.append((section, f"{section}\n{piece}" if section else piece))
    if not chunks and title:
        chunks = [("", title)]
    if not chunks:
        delete_post(post_id)
        return 0

    # Put the page title in front too, so each chunk knows what page it is from.
    vectors = embed([f"{title}\n{text}" for _, text in chunks], kind="doc")
    ensure_collection(len(vectors[0]))
    delete_post(post_id)
    points = [
        models.PointStruct(
            id=str(uuid.uuid5(_NS, f"{post_id}:{i}")),
            vector=vec,
            payload={
                "wp_post_id": post_id,
                "post_type": item.get("type", "post"),
                "title": title,
                "url": item.get("link", ""),
                "modified": item.get("modified", ""),
                "chunk_index": i,
                "section": section,
                "text": text,
            },
        )
        for i, ((section, text), vec) in enumerate(zip(chunks, vectors))
    ]
    _qdrant.upsert(settings.qdrant_collection, points=points, wait=True)
    return len(points)


def indexed_post_ids() -> set[int]:
    """All wp_post_id values currently stored in Qdrant."""
    ids: set[int] = set()
    if not _qdrant.collection_exists(settings.qdrant_collection):
        return ids
    offset = None
    while True:
        points, offset = _qdrant.scroll(
            settings.qdrant_collection,
            limit=1000,
            offset=offset,
            with_payload=["wp_post_id"],
            with_vectors=False,
        )
        ids.update(int(p.payload["wp_post_id"]) for p in points)
        if offset is None:
            return ids


def search(query: str, limit: int | None = None, threshold: float | None = None) -> list[dict]:
    """Return the best-matching chunks with score >= threshold (cosine, 0..1)."""
    if not _qdrant.collection_exists(settings.qdrant_collection):
        return []
    vector = embed([query], kind="query")[0]
    result = _qdrant.query_points(
        settings.qdrant_collection,
        query=vector,
        limit=limit or settings.top_k,
        score_threshold=settings.similarity_threshold if threshold is None else threshold,
        with_payload=True,
    )
    return [{"score": round(p.score, 4), **p.payload} for p in result.points]


def health() -> dict:
    status = {}
    try:
        status["qdrant"] = "ok" if _qdrant.get_collections() is not None else "error"
    except Exception as e:  # noqa: BLE001
        status["qdrant"] = f"error: {e}"
    try:
        r = httpx.get(f"{settings.ollama_base_url}/api/tags", timeout=5)
        names = {m["name"] for m in r.json().get("models", [])}
        want = settings.ollama_embed_model
        found = want in names or f"{want}:latest" in names
        status["ollama"] = "ok" if found else f"running, but '{want}' not pulled"
    except Exception as e:  # noqa: BLE001
        status["ollama"] = f"error: {e}"
    return status
