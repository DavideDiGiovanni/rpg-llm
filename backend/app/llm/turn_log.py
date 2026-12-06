from pathlib import Path
from typing import Any

from app.core.storage import Project
from app.llm.provider import ChatMessage
from app.training.collection import append_jsonl


def turn_log_path(project: Project) -> Path:
    return project.root / ".local" / "logs" / "turns.jsonl"


def turn_prompts_dir(project: Project) -> Path:
    return project.root / ".local" / "logs" / "prompts"


def append_turn_log(project: Project, record: dict[str, Any]) -> None:
    """Record a turn of the Game profile: the estimated tokens of each part of its prompt, the tokens the provider
    counted and how long the reply took."""
    append_jsonl(turn_log_path(project), record)


def write_turn_prompt(project: Project, record: dict[str, Any], messages: list[ChatMessage], reply: str) -> Path:
    """Write the whole prompt of a turn and its reply to a Markdown file of its own, to read what the model received.

    Each message keeps its text as it was sent, inside a fence, so its own headings stay apart from the file's.
    """
    folder = turn_prompts_dir(project) / record["session"]
    folder.mkdir(parents=True, exist_ok=True)
    stamp = record["time"].replace(":", "").replace("+0000", "")
    name = f"{stamp}-{record['seat'].lstrip('@')}"
    path = folder / f"{name}.md"
    copies = 1
    while path.exists():
        copies += 1
        path = folder / f"{name}-{copies}.md"
    details = ", ".join(f"{key}: {record[key]}" for key in ("model", "seconds", "prompt_tokens", "reply_tokens"))
    parts = [f"# {record['seat']} · {record['time']}", details]
    sections = [*((message["role"], message["content"]) for message in messages), ("reply", reply)]
    for number, (role, content) in enumerate(sections, start=1):
        parts.append(f"## {number}. {role}\n\n~~~~~text\n{content}\n~~~~~")
    path.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
    return path
