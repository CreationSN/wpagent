import pytest

from app import history


@pytest.fixture(autouse=True)
def temp_history(tmp_path, monkeypatch):
    """Tests never write to the real data/edit_history.jsonl."""
    monkeypatch.setattr(history, "HISTORY_FILE", tmp_path / "edit_history.jsonl")
