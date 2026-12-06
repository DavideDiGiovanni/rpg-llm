"""Turn the Memory model training data into examples: ./rpg training-export [--model M] [--since DATE]."""

import argparse
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.memories.models import memory_id
from app.paths import REPO_ROOT


# The decisions that settle a proposal; an edit only changes its text.
SETTLED = {"approved", "archived", "dismissed", "pending"}
KEPT = {"approved", "archived"}
# The tasks of the memory analysis, which carry no task in the collected records.
THIRD_PERSON, FIRST_PERSON = "memories", "recall"
BEFORE_IDS = "collected before entry ids"

Record = dict[str, Any]
Reviews = dict[tuple[str | None, str], dict[str, Any]]


class LeftOut(Exception):
    """Why a record cannot become an example, at least not yet."""


@dataclass
class Batch:
    """The latest analysis of a range of messages for one NPC: its first and last attempts."""

    first: Record
    last: Record
    manual: list[Record] = field(default_factory=list)

    @property
    def key(self) -> tuple[str, str, int, int]:
        return batch_key(self.first)


def batch_key(record: Record) -> tuple[str, str, int, int]:
    start, end = record["messages"]
    return record["session"], record["character"], start, end


def read_jsonl(path: Path) -> list[Record]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_batches(records: list[Record]) -> dict[tuple, Batch]:
    """The latest analysis of each batch: a first attempt starts an analysis and a second one completes it."""
    batches: dict[tuple, Batch] = {}
    for record in records:
        key = batch_key(record)
        if record["attempt"] == 1:
            batches[key] = Batch(first=record, last=record)
        elif key in batches:
            batches[key].last = record
    return batches


def final_reviews(events: list[Record]) -> Reviews:
    """For each task and proposal, its settled status and its latest text, source and intensity.

    The events of the memory analysis carry no task.
    """
    reviews: Reviews = {}
    for event in events:
        if event["decision"] == "added":
            continue
        review = reviews.setdefault((event.get("task"), event["id"]), {"status": None})
        if event["decision"] in SETTLED:
            review["status"] = event["decision"]
        elif event.get("reason") == "integration":
            # The app joined the proposal to an earlier memory, which carries the fact from then on.
            review["status"] = "merged"
        for name in ("text", "source", "intensity", "now"):
            if event.get(name):
                review[name] = event[name]
    return reviews


def kept(reviews: Reviews, task: str | None, item_id: str) -> dict[str, Any] | None:
    """The review of a proposal the tester kept, None for one left out of the reply, LeftOut while undecided."""
    review = reviews.get((task, item_id), {"status": None})
    if review["status"] in (None, "pending"):
        raise LeftOut("pending decisions")
    return review if review["status"] in KEPT else None


def entry_id(outcome: Record) -> str:
    if "id" not in outcome:
        raise LeftOut(BEFORE_IDS)
    return outcome["id"]


def accepted(record: Record) -> list[Record]:
    return [outcome for outcome in record["proposals"] if outcome["outcome"] == "accepted"]


def memories_reply(batch: Batch, reviews: Reviews) -> list[Record]:
    """The memories the model should have proposed in the third person."""
    proposed = {memory_id(proposal["text"]): proposal for proposal in reply_of(batch.last)["proposals"]}
    memories = []
    for proposal_id in analysis_ids(batch.last):
        review = kept(reviews, None, proposal_id)
        if review is None or proposal_id not in proposed:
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


def recall_reply(batch: Batch, reviews: Reviews) -> list[Record]:
    """The memories the NPC should have recalled in the first person."""
    proposed = {memory_id(memory["memory"]): memory for memory in reply_of(batch.last)["memories"]}
    memories = []
    for proposal_id in analysis_ids(batch.last):
        review = kept(reviews, None, proposal_id)
        if review is None or proposal_id not in proposed:
            continue
        original = proposed[proposal_id]
        # The model's order and fields, such as the short line, which the tester does not edit.
        memories.append({
            **original, "memory": review.get("text", original["memory"]),
            "intensity": review.get("intensity", original["intensity"]),
        })
    for added in batch.manual:
        memories.append({
            "intensity": added["intensity"], "message": added["message_number"], "memory": added["text"], "gist": "",
        })
    return sorted(memories, key=lambda memory: memory["message"])


def analysis_ids(record: Record) -> list[str]:
    return list(dict.fromkeys(
        outcome["id"] for outcome in record["proposals"] if outcome["outcome"] in ("accepted", "flagged")
    ))


def world_reply(record: Record, reply: Record, reviews: Reviews) -> Record:
    """The approved events and entries; an entry later replaced by a new version was true at the time."""
    outcomes = iter(record["proposals"])
    chosen: Record = {}
    for section in ("events", "characters", "locations"):
        chosen[section] = []
        for item in reply[section]:
            outcome = next(outcomes)
            if outcome["outcome"] == "accepted" and (review := kept(reviews, "world", entry_id(outcome))):
                chosen[section].append({**item, "text": review.get("text", item["text"])})
    return chosen


def profile_reply(record: Record, reply: Record, reviews: Reviews) -> Record:
    chosen = []
    for item, outcome in zip(reply["proposals"], record["proposals"], strict=True):
        if outcome["outcome"] == "accepted" and (review := kept(reviews, "profile", entry_id(outcome))):
            bond = {"bond": review.get("bond") or ""} if "bond" in item else {}
            chosen.append({**item, "text": review.get("text", item["text"]), **bond})
    return {**({"now": now_reply(record, reply, reviews)} if "now" in reply else {}), "proposals": chosen}


def now_reply(record: Record, reply: Record, reviews: Reviews) -> Record:
    """«Now» is applied without a review: kept as the model wrote it unless the tester undid it, or as the tester
    corrected it by hand."""
    review = reviews.get(("now", record.get("change") or ""))
    if review is None:
        return reply["now"]
    if review["status"] == "dismissed":
        raise LeftOut("«Now» undone")
    return {**reply["now"], **review.get("now", {})}


def aliases_reply(record: Record, reply: Record, reviews: Reviews) -> Record:
    """Each link with the names the tester approved; a link without approved names is left out."""
    chosen = []
    for item, outcome in zip(reply["links"], record["proposals"], strict=True):
        if outcome["outcome"] != "accepted":
            continue
        if "ids" not in outcome:
            raise LeftOut(BEFORE_IDS)
        names = [review["text"] for name_id in outcome["ids"] if (review := kept(reviews, "aliases", name_id))]
        if names:
            chosen.append({**item, "names": names})
    return {"links": chosen}


def merged(item: Record, review: dict[str, Any]) -> Record:
    return {**item, "text": review.get("text", item["text"]), "source": review.get("source", item["source"])}


def rewrite_reply(record: Record, reply: Record, reviews: Reviews) -> Record:
    by_number = {item["number"]: item for item in reply["rewrites"]}
    chosen = [
        merged(by_number[outcome["number"]], review) for outcome in accepted(record)
        if (review := kept(reviews, "merge", entry_id(outcome)))
    ]
    return {"rewrites": chosen}


def reorganize_reply(record: Record, reply: Record, reviews: Reviews) -> Record:
    """The approved merges and the archivings the tester did not restore."""
    outcomes = iter(record["proposals"])
    merges, archivings = [], []
    for item in reply["merges"]:
        outcome = next(outcomes)
        if outcome["outcome"] == "accepted" and (review := kept(reviews, "merge", entry_id(outcome))):
            merges.append(merged(item, review))
    for item in reply["archives"]:
        outcome = next(outcomes)
        if outcome["outcome"] != "accepted":
            continue
        if reviews.get(("archive", entry_id(outcome)), {}).get("status") != "approved":
            archivings.append(item)
    return {"merges": merges, "archives": archivings}


# The tasks the tester reviews. The others, such as the unifications and the compaction summary, have no known
# wrong answer: trained on as they are, they would teach the model its own mistakes.
TASK_REPLIES: dict[str, Callable[[Record, Record, Reviews], Record]] = {
    "world": world_reply, "profile": profile_reply, "aliases": aliases_reply,
    "rewrite": rewrite_reply, "reorganize": reorganize_reply,
}


def reply_of(record: Record) -> Record:
    try:
        reply = json.loads(record["response"])
    except (ValueError, KeyError, TypeError):
        raise LeftOut("failed attempts") from None
    if "error" in record or not isinstance(reply, dict):
        raise LeftOut("failed attempts")
    return reply


def latest_task_attempts(records: list[Record]) -> list[Record]:
    """The attempts of the reviewed tasks; for the world only the latest analysis of each range of messages."""
    latest: dict[tuple, Record] = {}
    for index, record in enumerate(records):
        key = ("world", record["session"], *record["messages"]) if record["task"] == "world" else (index,)
        latest[key] = record
    return list(latest.values())


@dataclass
class Examples:
    sft: list[Record] = field(default_factory=list)
    dpo: list[Record] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)

    def add(self, task: str, prompt: list[Record], chosen: Record, rejected: str, changed: bool, **details: Any) -> None:
        """An example with the expected reply, and a preference pair when the model's reply differs from it."""
        content = json.dumps(chosen, ensure_ascii=False)
        self.sft.append({"task": task, "messages": [*prompt, {"role": "assistant", "content": content}], **details})
        self.counts["used"] += 1
        self.counts[f"used: {task}"] += 1
        if changed:
            self.dpo.append({"task": task, "prompt": prompt, "chosen": content, "rejected": rejected, **details})
            self.counts["preference pairs"] += 1

    def leave_out(self, task: str, reason: str) -> None:
        self.counts[f"left out: {task}: {reason}"] += 1


def same_items(left: list[Record], right: list[Record]) -> bool:
    def canonical(item: Record) -> str:
        return json.dumps(item, ensure_ascii=False, sort_keys=True)

    return sorted(map(canonical, left)) == sorted(map(canonical, right))


def add_analysis(examples: Examples, task: str, batches: dict[tuple, Batch], reviews: Reviews) -> None:
    """The examples of the memory analysis: the prompt of each batch's first attempt, the proposals of its last."""
    reply, items = (memories_reply, "proposals") if task == THIRD_PERSON else (recall_reply, "memories")
    for batch in batches.values():
        try:
            memories = reply(batch, reviews)
        except LeftOut as reason:
            examples.leave_out(task, str(reason))
            continue
        try:
            changed = not same_items(memories, reply_of(batch.first)[items])
        except LeftOut:
            changed = True
        session, character, start, end = batch.key
        details = {
            "model": batch.first["model"], "instructions_hash": batch.first["instructions_hash"],
            "session": session, "character": character, "message_range": [start, end],
        }
        examples.add(task, batch.first["prompt"], {items: memories}, batch.first["response"], changed, **details)


def add_tasks(examples: Examples, records: list[Record], reviews: Reviews) -> None:
    for record in latest_task_attempts(records):
        task = record["task"]
        try:
            reply = reply_of(record)
            chosen = TASK_REPLIES[task](record, reply, reviews)
        except LeftOut as reason:
            examples.leave_out(task, str(reason))
            continue
        details = {
            "model": record["model"], "instructions_hash": record["instructions_hash"],
            **{name: record[name] for name in ("session", "campaign", "character") if name in record},
        }
        examples.add(task, record["prompt"], chosen, record["response"], chosen != reply, **details)


def export(root: Path, model: str | None = None, since: str | None = None) -> Counter:
    directory = root / ".local" / "training"
    records = [
        record for record in read_jsonl(directory / "proposals.jsonl")
        if record.get("prompt") and (not model or record.get("model") == model)
        and (not since or record["time"] >= since)
    ]
    examples = Examples()
    analyses: dict[str, list[Record]] = {THIRD_PERSON: [], FIRST_PERSON: []}
    tasks: list[Record] = []
    for record in records:
        if "task" not in record:
            analyses[FIRST_PERSON if record.get("voice") == "first" else THIRD_PERSON].append(record)
        elif record["task"] in TASK_REPLIES:
            tasks.append(record)
        else:
            examples.leave_out(record["task"], "not reviewed by the tester")
    batches = {task: read_batches(analysis) for task, analysis in analyses.items()}
    events = read_jsonl(directory / "reviews.jsonl")
    for event in events:
        if event["decision"] != "added":
            continue
        for task_batches in batches.values():
            for (session, character, start, end), batch in task_batches.items():
                same_npc = (session, character) == (event["session"], event["character"])
                if same_npc and start <= event["message_number"] <= end:
                    batch.manual.append(event)
                    break
    reviews = final_reviews(events)
    for task, task_batches in batches.items():
        add_analysis(examples, task, task_batches, reviews)
    add_tasks(examples, tasks, reviews)
    output = directory / "export"
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("sft.jsonl", examples.sft), ("dpo.jsonl", examples.dpo)):
        (output / name).write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return examples.counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="keep only the attempts of this model, such as gemma4:12b")
    parser.add_argument("--since", help="keep only the attempts from this date on, such as 2026-12-01")
    args = parser.parse_args(argv)
    counts = export(REPO_ROOT, args.model, args.since)
    print(f"Examples: {counts['used']}; preference pairs: {counts['preference pairs']}.")
    for label, count in sorted(counts.items()):
        if label.startswith(("used: ", "left out: ")):
            print(f"  {label}: {count}")
    print(f"Examples written to {REPO_ROOT / '.local' / 'training' / 'export'}.")


if __name__ == "__main__":
    main()
