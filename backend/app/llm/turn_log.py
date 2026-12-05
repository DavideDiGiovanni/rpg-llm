from pathlib import Path
from typing import Any

from app.core.storage import Project
from app.training.collection import append_jsonl


def turn_log_path(project: Project) -> Path:
    return project.root / ".local" / "logs" / "turns.jsonl"


def append_turn_log(project: Project, record: dict[str, Any]) -> None:
    """Record a turn of the Game profile: the estimated tokens of each part of its prompt, the tokens the provider
    counted and how long the reply took."""
    append_jsonl(turn_log_path(project), record)
