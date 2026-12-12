"""Reads all settings from .env once, so other files just import `settings`."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _int(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    allowed_telegram_user_id: int = _int("ALLOWED_TELEGRAM_USER_ID", 0)

    wp_base_url: str = os.getenv("WP_BASE_URL", "http://127.0.0.1:8080").rstrip("/")
    wp_username: str = os.getenv("WP_USERNAME", "")
    wp_app_password: str = os.getenv("WP_APP_PASSWORD", "")
    sync_secret: str = os.getenv("SYNC_SECRET", "")

    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    ollama_chat_model: str = os.getenv("OLLAMA_CHAT_MODEL", "qwen3.5:4b")
    ollama_embed_model: str = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
    ollama_num_ctx: int = _int("OLLAMA_NUM_CTX", 4096)

    qdrant_url: str = os.getenv("QDRANT_URL", "http://127.0.0.1:6333")
    qdrant_collection: str = os.getenv("QDRANT_COLLECTION", "wp_content")
    qdrant_api_key: str = os.getenv("QDRANT_API_KEY", "")

    similarity_threshold: float = float(os.getenv("SIMILARITY_THRESHOLD", "0.5"))
    top_k: int = _int("TOP_K", 4)
    chunk_size: int = _int("CHUNK_SIZE", 700)
    chunk_overlap: int = _int("CHUNK_OVERLAP", 120)
    max_reply_chars: int = _int("MAX_REPLY_CHARS", 1200)


settings = Settings()
