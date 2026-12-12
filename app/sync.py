"""Sync logic shared by the API, the Telegram /sync command (Phase 3) and the CLI.

Run a full sync from the terminal:   python -m app.sync
"""
import logging

from . import rag, wp_client

log = logging.getLogger("sync")


def sync_one(post_id: int, post_type: str | None = None) -> dict:
    """Re-read one post from WordPress and update Qdrant to match it."""
    item = wp_client.get_item(post_id, post_type)
    if item is None:
        rag.delete_post(post_id)
        result = {"wp_post_id": post_id, "action": "deleted", "chunks": 0, "reason": "not found"}
    else:
        chunks = rag.index_post(item)
        action = "indexed" if chunks else "removed"
        result = {"wp_post_id": post_id, "action": action, "chunks": chunks,
                  "title": item["title"], "status": item["status"]}
    log.info("sync_one %s", result)
    return result


def remove_one(post_id: int) -> dict:
    rag.delete_post(post_id)
    result = {"wp_post_id": post_id, "action": "deleted", "chunks": 0}
    log.info("remove_one %s", result)
    return result


def sync_all() -> dict:
    """Index every published post/page, then drop vectors for posts that no
    longer exist or are no longer published."""
    seen: set[int] = set()
    total_chunks, errors = 0, []
    for item in wp_client.iter_published():
        seen.add(item["id"])
        try:
            total_chunks += rag.index_post(item)
        except Exception as e:  # noqa: BLE001 - keep going, report at the end
            errors.append({"wp_post_id": item["id"], "error": str(e)})
            log.exception("Failed to index post %s", item["id"])

    stale = rag.indexed_post_ids() - seen
    for post_id in stale:
        rag.delete_post(post_id)

    result = {"posts_indexed": len(seen) - len(errors), "chunks": total_chunks,
              "stale_removed": sorted(stale), "errors": errors}
    log.info("sync_all %s", result)
    return result


if __name__ == "__main__":
    import json

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    print(json.dumps(sync_all(), indent=2, ensure_ascii=False))
