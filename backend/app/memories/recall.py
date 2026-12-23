from collections.abc import Callable, Iterator
from copy import deepcopy
from functools import partial
from time import monotonic
from typing import Any

from app.core.models import Session
from app.core.prompts import prompt_text
from app.i18n import AppError, Language
from app.llm.provider import ChatMessage, ChatProvider, GameProfile
from app.llm.structured import elapsed, generate_with_output_retry, json_request, parse_items
from app.llm.tokens import estimate_tokens
from app.memories.batches import MEMORY_CARRY_MESSAGES, RECENT_MEMORY_LIMIT, BatchResult, MemoryLog
from app.memories.checks import (
    SECOND_PERSON,
    TOLERATED_LENGTH,
    anchored,
    cut_to_length,
    names_itself,
    repeats_known,
)
from app.memories.models import (
    GIST_LENGTH,
    MemoryEntry,
    MemoryEvidence,
    MemoryState,
    RecalledMemory,
    Recollection,
    memory_id,
)
from app.scenes.context import cut_points
from app.scenes.transcript import (
    STORED_QUOTE_LENGTH,
    copies_words,
    story_message_numbers,
    transcript_items,
)


RECALL_SCHEMA = Recollection.model_json_schema()
# The length is asked in the prompt; in the schema the model would read it as a target.
MEMORY_LIMIT = RECALL_SCHEMA["$defs"]["RecalledMemory"]["properties"]["memory"].pop("maxLength")


def recall_messages(
    session: Session, npc: str, known: list[MemoryEntry], start: int, end: int, carry: int,
    *, instructions: str, language: Language, location: str = "", others: list[str] | None = None,
    npc_intro: str = "", exit_message: int | None = None, authors: dict[str, str] | None = None,
    prior_knowledge: dict[str, str] | None = None, speech: str = "", priorities: dict[str, Any] | None = None,
) -> list[ChatMessage]:
    """The first-person request: the NPC recalls the messages of its presence, with the earlier ones as context."""
    transcript = transcript_items(session, carry, end, authors=authors)
    self_role = prompt_text("memory.self_role", language, npc=npc)
    sources = {
        "you_are": npc,
        "who_you_are": npc_intro,
        **({"your_voice": speech} if speech else {}),
        **({"your_priorities": priorities} if priorities else {}),
        "location": location,
        "others_present": others or [],
        **({"scene_in_turns": prompt_text("memory.turns_note", language, role=self_role)} if authors else {}),
        **({"you_already_knew_of": prior_knowledge} if prior_knowledge else {}),
        "memories_you_have": [entry.text for entry in known[-RECENT_MEMORY_LIMIT:]],
        **({"you_leave_at_message": exit_message} if exit_message and start < exit_message <= end else {}),
        "before": [message for message in transcript if message["message_number"] <= start],
        "scene": [message for message in transcript if message["message_number"] > start],
    }
    return json_request(instructions, sources)


def shortener(shortened: set[str]) -> Callable[[Any], Any]:
    """Cut a memory a little over its limit at the end of a sentence, so it reaches the review rather than being lost;
    the texts cut are added to shortened."""
    def shorten(item: Any) -> Any:
        text = item.get("memory") if isinstance(item, dict) else None
        if isinstance(text, str) and MEMORY_LIMIT < len(text.strip()) <= MEMORY_LIMIT * TOLERATED_LENGTH:
            item = {**item, "memory": cut_to_length(text.strip(), MEMORY_LIMIT)}
            shortened.add(item["memory"])
        return item
    return shorten


def short_line(gist: str) -> str | None:
    if not gist:
        return None
    return gist if len(gist) <= GIST_LENGTH else cut_to_length(gist, GIST_LENGTH)


def recalled_entry(
    memory: RecalledMemory, session: Session, index: int, language: Language, npc: str = "", shortened: bool = False,
) -> MemoryEntry:
    """The pending memory of a recollection; the heuristic checks only flag it, as warnings for the review."""
    content = session.messages[index].content
    checks = [
        ("second_person", SECOND_PERSON.search(memory.memory)),
        ("third_person", bool(npc) and names_itself(memory.memory, npc)),
        ("copied_words", copies_words(memory.memory, content)),
        ("unanchored", not anchored(memory.memory, session, index)),
        ("shortened", shortened),
    ]
    excerpt = content.strip()[:STORED_QUOTE_LENGTH]
    return MemoryEntry(
        id=memory_id(memory.memory), text=memory.memory, source=prompt_text("memory.lived", language),
        intensity=memory.intensity, gist=short_line(memory.gist),
        evidence=[MemoryEvidence(message_number=index + 1, quote=excerpt)] if len(excerpt) >= 8 else [],
        session=session.id, message_numbers=[index + 1], story_date=session.date_at(index + 1),
        flagged_by=next((check for check, failed in checks if failed), None), voice="first",
    )


def recall_batch(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider], session: Session,
    messages: list[ChatMessage], start: int, end: int, carry: int, known_ids: set[str], log: MemoryLog,
    *, language: Language, npc: str = "", known_texts: list[str] | None = None,
) -> BatchResult:
    """Ask the NPC to recall the messages, keeping each memory whose message lies within them.

    A memory that mostly repeats one the NPC already holds, or one proposed earlier in this recollection, is dropped.
    """
    known_texts = list(known_texts or [])
    numbers = story_message_numbers(session, start, end)
    if not numbers:
        return BatchResult(end=end, additions=[], rejected=0)
    schema = deepcopy(RECALL_SCHEMA)
    schema["$defs"]["RecalledMemory"]["properties"]["message"]["enum"] = numbers
    started = monotonic()
    result = generate_with_output_retry(profile, provider_factory, messages, schema=schema)
    seconds = elapsed(started)
    outcomes: list[dict[str, Any]] = []
    additions: list[MemoryEntry] = []
    rejected = 0
    try:
        shortened: set[str] = set()
        recalled, dropped = parse_items(result, RecalledMemory, "memories", prepare=shortener(shortened))
        for problem in dropped:
            rejected += 1
            outcomes.append({**problem, "outcome": "rejected", "check": "invalid"})
        recollection = Recollection(memories=recalled)
        for memory in recollection.memories:
            outcome: dict[str, Any] = {"id": memory_id(memory.memory), "text": memory.memory}
            index = memory.message - 1
            if not start <= index < end or not session.messages[index].in_story:
                rejected += 1
                outcomes.append({**outcome, "outcome": "rejected", "check": "message_range"})
                continue
            entry = recalled_entry(memory, session, index, language, npc, memory.memory in shortened)
            if entry.id in known_ids:
                outcomes.append({**outcome, "outcome": "known"})
                continue
            if repeats_known(entry.text, known_texts):
                rejected += 1
                outcomes.append({**outcome, "outcome": "rejected", "check": "known_similar"})
                continue
            known_ids.add(entry.id)
            known_texts.append(entry.text)
            additions.append(entry)
            outcomes.append({**outcome, **({"outcome": "flagged", "check": entry.flagged_by} if entry.flagged_by
                                           else {"outcome": "accepted"})})
        return BatchResult(end=end, additions=additions, rejected=rejected)
    finally:
        log({
            "messages": [start + 1, end], "context_from": carry + 1, "attempt": 1, "done_reason": result.done_reason,
            "response": result.content, "proposals": outcomes, "prompt": messages, "schema": schema,
            "seconds": seconds, "usage": result.usage,
        })


def recall(
    session: Session, npc: str, state: MemoryState, stop: int, profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], log: MemoryLog,
    *, instructions: str, location: str, language: Language, others: list[str] | None = None,
    joined_at: int = 0, npc_intro: str = "",
    exit_message: int | None = None, authors: dict[str, str] | None = None,
    prior_knowledge: dict[str, str] | None = None, speech: str = "", priorities: dict[str, Any] | None = None,
) -> Iterator[BatchResult]:
    """Recall the unreviewed part of the NPC's presence at once, split at turn boundaries only when it does not fit."""
    start = max(joined_at, state.analyzed_messages)
    known_ids = {entry.id for entry in state.entries}
    known_entries = [entry for entry in state.entries if entry.status in ("approved", "pending")]
    additions: list[MemoryEntry] = []
    max_prompt = profile.options.num_ctx - profile.options.num_predict
    request = partial(
        recall_messages, session, npc, instructions=instructions, language=language, location=location,
        others=others, npc_intro=npc_intro, exit_message=exit_message, authors=authors, prior_knowledge=prior_knowledge,
        speech=speech, priorities=priorities,
    )

    def carry_from(first: int) -> int:
        return max(joined_at, first - MEMORY_CARRY_MESSAGES)

    def batch(first: int, last: int) -> BatchResult:
        known = known_entries + additions
        result = recall_batch(
            profile, provider_factory, session, request(known, first, last, carry_from(first)), first, last,
            carry_from(first), known_ids, log, language=language, npc=npc,
            known_texts=[entry.text for entry in known],
        )
        additions.extend(result.additions)
        return result

    batch_start = batch_end = start
    for end in [*cut_points(session.messages, start, stop), stop]:
        if end <= batch_end:
            continue
        if estimate_tokens(request(known_entries + additions, batch_start, end, carry_from(batch_start))) > max_prompt:
            if batch_end == batch_start:
                raise AppError("error.memory_profile.context_too_small", status_code=422)
            yield batch(batch_start, batch_end)
            batch_start = batch_end
            if estimate_tokens(request(known_entries + additions, batch_start, end, carry_from(batch_start))) > max_prompt:
                raise AppError("error.memory_profile.context_too_small", status_code=422)
        batch_end = end
    yield batch(batch_start, batch_end)
