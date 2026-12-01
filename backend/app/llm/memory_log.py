from pathlib import Path
from typing import Any

from app.core.storage import Project
from app.training.collection import append_jsonl, append_proposals, instructions_hash


# The full request of a model call: kept in its record for the training data, left out of the memory log.
REQUEST_FIELDS = ("prompt", "schema")


def memory_log_path(project: Project) -> Path:
    return project.root / ".local" / "logs" / "memory-analysis.jsonl"


def append_memory_log(project: Project, record: dict[str, Any]) -> None:
    append_jsonl(memory_log_path(project), {key: value for key, value in record.items() if key not in REQUEST_FIELDS})


def record_analysis(project: Project, record: dict[str, Any], *, collecting: bool) -> None:
    """Write a Memory profile call to the memory log and, while collecting training data, with its full request."""
    append_memory_log(project, record)
    if collecting and record.get("prompt"):
        append_proposals(project, {**record, "instructions_hash": instructions_hash(record["prompt"][0]["content"])})
