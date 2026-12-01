import re
from collections.abc import Iterator
from copy import deepcopy
from functools import partial
from typing import Any, Callable

from app.core.models import Session
from app.i18n import AppError, Language
from app.llm.provider import ChatMessage, ChatProvider, GameProfile
from app.llm.structured import generate_with_output_retry, json_request, parse_reply
from app.llm.tokens import estimate_tokens
from app.memories.batches import MEMORY_CARRY_MESSAGES, RECENT_MEMORY_LIMIT, BatchResult, MemoryLog
from app.memories.checks import FIRSTHAND, SECOND_PERSON
from app.memories.models import MemoryEntry, MemoryEvidence, MemoryState, RecalledMemory, Recollection, memory_id
from app.scenes.context import cut_points
from app.scenes.transcript import (
    ROLE_LABELS,
    STORED_QUOTE_LENGTH,
    copies_words,
    story_message_numbers,
    transcript_items,
)
from app.world.aliases import name_key


RECALL_SCHEMA = Recollection.model_json_schema()
TURNS_NOTE = ("I messaggi con ruolo «{npc} (questo PNG)» sono ciò che hai detto e fatto tu; "
              "tutti gli altri sono ciò che hai percepito.")


def recall_messages(
    session: Session, npc: str, known: list[MemoryEntry], start: int, end: int, carry: int,
    *, instructions: str, player_name: str, location: str = "", others: list[str] | None = None,
    npc_intro: str = "", exit_message: int | None = None, player_reputation: str = "",
    authors: dict[str, str] | None = None, prior_knowledge: dict[str, str] | None = None,
) -> list[ChatMessage]:
    """The first-person request: the NPC recalls the messages of its presence, with the earlier ones as context.

    The player's messages are labelled with the player character's name, so that their «I» is not taken for the NPC's.
    """
    roles = {**ROLE_LABELS, "user": f"{ROLE_LABELS['user']} ({player_name})"}
    transcript = transcript_items(session, carry, end, roles, authors)
    sources = {
        "tu_sei": npc,
        "chi_sei": npc_intro,
        "personaggio_del_giocatore": player_name,
        **({"reputazione_del_giocatore": player_reputation} if player_reputation else {}),
        "luogo": location,
        "altri_presenti": others or [],
        **({"scena_a_turni": TURNS_NOTE.format(npc=npc)} if authors else {}),
        **({"sapevi_già_di": prior_knowledge} if prior_knowledge else {}),
        "ricordi_che_hai_già": [entry.text for entry in known[-RECENT_MEMORY_LIMIT:]],
        **({"esci_al_messaggio": exit_message} if exit_message and start < exit_message <= end else {}),
        "prima": [message for message in transcript if message["message_number"] <= start],
        "scena": [message for message in transcript if message["message_number"] > start],
    }
    return json_request(instructions, sources)


def recalled_entry(
    memory: RecalledMemory, session: Session, index: int, language: Language,
    unused_players: re.Pattern[str] | None,
) -> MemoryEntry:
    """The pending memory of a recollection; the heuristic checks only flag it, as warnings for the review."""
    content = session.messages[index].content
    checks = [
        ("second_person", SECOND_PERSON.search(memory.ricordo)),
        ("copied_words", copies_words(memory.ricordo, content)),
        ("unused_player", unused_players and unused_players.search(name_key(memory.ricordo))),
    ]
    excerpt = content.strip()[:STORED_QUOTE_LENGTH]
    return MemoryEntry(
        id=memory_id(memory.ricordo), text=memory.ricordo, source=FIRSTHAND[language], intensity=memory.intensita,
        evidence=[MemoryEvidence(message_number=index + 1, quote=excerpt)] if len(excerpt) >= 8 else [],
        session=session.id, message_numbers=[index + 1], story_date=session.date_at(index + 1),
        flagged_by=next((check for check, failed in checks if failed), None), voice="first",
    )


def recall_batch(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider], session: Session,
    messages: list[ChatMessage], start: int, end: int, carry: int, known_ids: set[str], log: MemoryLog,
    *, language: Language, unused_players: re.Pattern[str] | None = None,
) -> BatchResult:
    """Ask the NPC to recall the messages, keeping each memory whose message lies within them."""
    numbers = story_message_numbers(session, start, end)
    if not numbers:
        return BatchResult(end=end, additions=[], rejected=0)
    schema = deepcopy(RECALL_SCHEMA)
    schema["$defs"]["RecalledMemory"]["properties"]["messaggio"]["enum"] = numbers
    result = generate_with_output_retry(profile, provider_factory, messages, schema=schema)
    outcomes: list[dict[str, Any]] = []
    additions: list[MemoryEntry] = []
    rejected = 0
    try:
        recollection = parse_reply(result, Recollection)
        for memory in recollection.ricordi:
            outcome: dict[str, Any] = {"id": memory_id(memory.ricordo), "text": memory.ricordo}
            index = memory.messaggio - 1
            if not start <= index < end or not session.messages[index].in_story:
                rejected += 1
                outcomes.append({**outcome, "outcome": "rejected", "check": "message_range"})
                continue
            entry = recalled_entry(memory, session, index, language, unused_players)
            if entry.id in known_ids:
                outcomes.append({**outcome, "outcome": "known"})
                continue
            known_ids.add(entry.id)
            additions.append(entry)
            outcomes.append({**outcome, **({"outcome": "flagged", "check": entry.flagged_by} if entry.flagged_by
                                           else {"outcome": "accepted"})})
        return BatchResult(end=end, additions=additions, rejected=rejected)
    finally:
        log({
            "messages": [start + 1, end], "context_from": carry + 1, "attempt": 1, "done_reason": result.done_reason,
            "response": result.content, "proposals": outcomes, "prompt": messages, "schema": schema,
        })


def recall(
    session: Session, npc: str, state: MemoryState, stop: int, profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], log: MemoryLog,
    *, instructions: str, player_name: str, location: str, language: Language, others: list[str] | None = None,
    joined_at: int = 0, unused_players: re.Pattern[str] | None = None, npc_intro: str = "",
    exit_message: int | None = None, player_reputation: str = "", authors: dict[str, str] | None = None,
    prior_knowledge: dict[str, str] | None = None,
) -> Iterator[BatchResult]:
    """Recall the unreviewed part of the NPC's presence at once, split at turn boundaries only when it does not fit."""
    start = max(joined_at, state.analyzed_messages)
    known_ids = {entry.id for entry in state.entries}
    known_entries = [entry for entry in state.entries if entry.status in ("approved", "pending")]
    additions: list[MemoryEntry] = []
    max_prompt = profile.options.num_ctx - profile.options.num_predict
    request = partial(
        recall_messages, session, npc, instructions=instructions, player_name=player_name, location=location,
        others=others, npc_intro=npc_intro, exit_message=exit_message, player_reputation=player_reputation,
        authors=authors, prior_knowledge=prior_knowledge,
    )

    def carry_from(first: int) -> int:
        return max(joined_at, first - MEMORY_CARRY_MESSAGES)

    def batch(first: int, last: int) -> BatchResult:
        known = known_entries + additions
        result = recall_batch(
            profile, provider_factory, session, request(known, first, last, carry_from(first)), first, last,
            carry_from(first), known_ids, log, language=language, unused_players=unused_players,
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
