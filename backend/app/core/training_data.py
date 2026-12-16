"""The memory training data: analysis attempts and review events, kept only while the collection option is on."""

import json
import logging
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

from app.core.storage import Project


logger = logging.getLogger(__name__)

DismissReason = Literal["wrong_fact", "not_witnessed", "duplicate", "trivial", "wording"]
Decider = Literal["tester", "app"]


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    """Append one record to a JSONL file readable only by the user; a failure is logged and play goes on."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        path.chmod(0o600)
    except OSError as error:
        logger.warning("Could not write %s. %s", path.name, error)


def training_dir(project: Project) -> Path:
    return project.root / ".local" / "training"


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def instructions_hash(instructions: str) -> str:
    return sha256(instructions.encode("utf-8")).hexdigest()[:16]


def append_proposals(project: Project, record: dict[str, Any]) -> None:
    append_jsonl(training_dir(project) / "proposals.jsonl", record)


def append_review(
    project: Project, *, session: str | None, character: str | None, entry_id: str, by: Decider, decision: str,
    reason: str | None = None, **details: Any,
) -> None:
    record = {
        "time": now(), "session": session, "character": character, "id": entry_id, "by": by,
        "decision": decision, "reason": reason, **details,
    }
    append_jsonl(training_dir(project) / "reviews.jsonl", record)
