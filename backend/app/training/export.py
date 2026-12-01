"""Turn the memory training data into examples: ./rpg training-export [--model M] [--since DATE]."""

import argparse
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.memories.models import memory_id
from app.paths import REPO_ROOT


# The decisions that settle a proposal; an edit only changes its text.
SETTLED = {"approved", "archived", "dismissed", "pending"}
KEPT = {"approved", "archived"}


@dataclass
class Batch:
    """The latest analysis of a range of messages for one NPC: its first and last attempts."""

    first: dict[str, Any]
    last: dict[str, Any]
    manual: list[dict[str, Any]] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, str, int, int]:
        return batch_key(self.first)


def batch_key(record: dict[str, Any]) -> tuple[str, str, int, int]:
    start, end = record["messages"]
    return record["session"], record["character"], start, end


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_batches(records: list[dict[str, Any]], model: str | None, since: str | None) -> dict[tuple, Batch]:
    """The latest analysis of each batch: a first attempt starts an analysis and a second one completes it."""
    batches: dict[tuple, Batch] = {}
    for record in records:
        if "prompt" not in record or (model and record.get("model") != model) or (since and record["time"] < since):
            continue
        key = batch_key(record)
        if record["attempt"] == 1:
            batches[key] = Batch(first=record, last=record)
        elif key in batches:
            batches[key].last = record
    return batches


def final_reviews(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """For each proposal, its settled status and its latest text, source and intensity."""
    reviews: dict[str, dict[str, Any]] = {}
    for event in events:
        if event["decision"] == "added":
            continue
        review = reviews.setdefault(event["id"], {"status": None})
        if event["decision"] in SETTLED:
            review["status"] = event["decision"]
        elif event.get("reason") == "integration":
            # The app joined the proposal to an earlier memory, which carries the fact from then on.
            review["status"] = "merged"
        for name in ("text", "source", "intensity"):
            if event.get(name):
                review[name] = event[name]
    return reviews


def reply_proposals(record: dict[str, Any]) -> dict[str, dict[str, Any]]:
    try:
        proposals = json.loads(record["response"])["proposals"]
    except (ValueError, KeyError, TypeError):
        return {}
    return {memory_id(proposal["text"]): proposal for proposal in proposals}


def expected_reply(batch: Batch, reviews: dict[str, dict[str, Any]]) -> list[dict[str, Any]] | str:
    """The memories the model should have proposed, or why the batch cannot say it yet."""
    proposed = reply_proposals(batch.last)
    ids = list(dict.fromkeys(
        outcome["id"] for outcome in batch.last["proposals"] if outcome["outcome"] in ("accepted", "flagged")
    ))
    memories = []
    for proposal_id in ids:
        review = reviews.get(proposal_id, {"status": None})
        if review["status"] in (None, "pending"):
            return "pending decisions"
        if review["status"] not in KEPT or proposal_id not in proposed:
            continue
        original = proposed[proposal_id]
        memories.append({
            "evidence": original["evidence"],
            "text": review.get("text", original["text"]),
            "source": review.get("source", original["source"]),
            "intensity": review.get("intensity", original["intensity"]),
        })
    for added in batch.manual:
        memories.append({
            "evidence": [{"message_number": added["message_number"], "quote": added["quote"]}],
            "text": added["text"], "source": added["source"], "intensity": added["intensity"],
        })
    return sorted(memories, key=lambda memory: memory["evidence"][0]["message_number"])


def export(root: Path, model: str | None = None, since: str | None = None) -> Counter:
    directory = root / ".local" / "training"
    records = read_jsonl(directory / "proposals.jsonl")
    # Only the third-person memory analysis is exported for now: the other Memory tasks carry a task, and
    # first-person recollections have their own reply format.
    first_person = [record for record in records if "task" not in record and record.get("voice") == "first"]
    other_tasks = Counter(record["task"] for record in records if "task" in record and "prompt" in record)
    batches = read_batches(
        [record for record in records if "task" not in record and record.get("voice") != "first"], model, since,
    )
    events = read_jsonl(directory / "reviews.jsonl")
    for event in events:
        if event["decision"] != "added":
            continue
        for (session, character, start, end), batch in batches.items():
            same_npc = (session, character) == (event["session"], event["character"])
            if same_npc and start <= event["message_number"] <= end:
                batch.manual.append(event)
                break
    reviews = final_reviews(events)
    counts: Counter = Counter()
    if first_person:
        counts["left out: first-person analysis"] = len(read_batches(first_person, model, since))
    for task, number in other_tasks.items():
        counts[f"left out: {task} attempts, not exported yet"] = number
    sft, dpo = [], []
    for batch in batches.values():
        memories = expected_reply(batch, reviews)
        if isinstance(memories, str):
            counts[f"left out: {memories}"] += 1
            continue
        prompt = batch.first["prompt"]
        chosen = json.dumps({"proposals": memories}, ensure_ascii=False)
        session, character, start, end = batch.key
        details = {
            "model": batch.first["model"], "instructions_hash": batch.first["instructions_hash"],
            "session": session, "character": character, "message_range": [start, end],
        }
        sft.append({"messages": [*prompt, {"role": "assistant", "content": chosen}], **details})
        counts["used"] += 1
        rejected = batch.first["response"]
        if {memory["text"] for memory in memories} != {p["text"] for p in reply_proposals(batch.first).values()}:
            dpo.append({"prompt": prompt, "chosen": chosen, "rejected": rejected, **details})
            counts["preference pairs"] += 1
    output = directory / "export"
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("sft.jsonl", sft), ("dpo.jsonl", dpo)):
        (output / name).write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="keep only the analyses of this model, such as gemma4:12b")
    parser.add_argument("--since", help="keep only the analyses from this date on, such as 2026-12-01")
    args = parser.parse_args(argv)
    counts = export(REPO_ROOT, args.model, args.since)
    print(f"Batches used: {counts['used']}; preference pairs: {counts['preference pairs']}.")
    for reason, count in sorted(counts.items()):
        if reason.startswith("left out"):
            print(f"Batches {reason}: {count}.")
    print(f"Examples written to {REPO_ROOT / '.local' / 'training' / 'export'}.")


if __name__ == "__main__":
    main()
