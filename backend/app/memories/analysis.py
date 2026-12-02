import re
from collections.abc import Callable, Collection, Iterator
from copy import deepcopy
from functools import partial
from typing import Any

from pydantic import ValidationError

from app.core.models import Session
from app.core.prompts import prompt_text
from app.i18n import AppError, Language
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, ProviderError
from app.llm.structured import UNREADABLE_ANALYSIS, generate_with_output_retry, json_request
from app.llm.tokens import estimate_tokens
from app.memories.batches import MEMORY_CARRY_MESSAGES, RECENT_MEMORY_LIMIT, BatchResult, MemoryLog
from app.memories.checks import HeuristicMemory, UnsupportedMemory, UnverifiedMemory, validate_proposal
from app.memories.models import MemoryAnalysis, MemoryEntry, MemoryState, memory_id
from app.scenes.context import cut_points
from app.scenes.transcript import narrator_message_numbers, transcript_items
from app.world.aliases import name_key


# The memories asked of each batch, one per episode; replies with a few more are still read.
MAX_PROPOSALS = 3
# The proposals accepted per batch while collecting training data; those after MAX_PROPOSALS are flagged.
COLLECTION_MAX_PROPOSALS = 5
MAX_BATCH_TOKENS = 4_000
CORRECTION_RESERVE = 160
ANALYSIS_SCHEMA = MemoryAnalysis.model_json_schema()


def analysis_messages(
    session: Session, npc: str, known: list[MemoryEntry], start: int, end: int, carry: int,
    *, instructions: str, language: Language, player_name: str, location: str = "", others: list[str] | None = None,
    npc_intro: str = "", exit_message: int | None = None, player_reputation: str = "",
    authors: dict[str, str] | None = None, prior_knowledge: dict[str, str] | None = None,
) -> list[ChatMessage]:
    transcript = transcript_items(session, carry, end, authors=authors)
    known_text = [entry.text for entry in known[-RECENT_MEMORY_LIMIT:]]
    sources = {
        "npc": npc,
        "who_the_npc_is": npc_intro,
        **({"exits_at_message": exit_message} if exit_message and start < exit_message <= end else {}),
        "player_character": player_name,
        **({"player_reputation": player_reputation} if player_reputation else {}),
        "scene_location": location,
        "other_npcs_present": others or [],
        **({"scene_in_turns": prompt_text("memory.turns_note", language, npc=npc)} if authors else {}),
        **({"already_knew_of": prior_knowledge} if prior_knowledge else {}),
        "known_memories": known_text,
        "valid_evidence_numbers": narrator_message_numbers(session, start, end),
        "lead_in": [message for message in transcript if message["message_number"] <= start],
        "new_messages": [message for message in transcript if message["message_number"] > start],
    }
    return json_request(instructions, sources)


def analyze(
    session: Session, npc: str, state: MemoryState, stop: int, profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], log: MemoryLog,
    *, instructions: str, language: Language, player_name: str, location: str, others: list[str] | None = None,
    joined_at: int = 0,
    unused_players: re.Pattern[str] | None = None, npc_intro: str = "", exit_message: int | None = None,
    player_reputation: str = "", collecting: bool = False, authors: dict[str, str] | None = None,
    prior_knowledge: dict[str, str] | None = None,
) -> Iterator[BatchResult]:
    """Analyze the unreviewed turns batch by batch, yielding each result so it can be saved at once."""
    start = max(joined_at, state.analyzed_messages)
    boundaries = [*cut_points(session.messages, start, stop), stop]
    additions: list[MemoryEntry] = []
    known_ids = {entry.id for entry in state.entries}
    known_entries = [entry for entry in state.entries if entry.status in ("approved", "pending")]
    max_prompt = profile.options.num_ctx - profile.options.num_predict - CORRECTION_RESERVE
    carry = max(joined_at, start - MEMORY_CARRY_MESSAGES)
    batch_end = start
    request = partial(
        analysis_messages, session, npc, instructions=instructions, language=language, player_name=player_name,
        location=location,
        others=others, npc_intro=npc_intro, exit_message=exit_message, player_reputation=player_reputation,
        authors=authors, prior_knowledge=prior_knowledge,
    )
    for end in boundaries:
        if end <= start:
            continue
        known = known_entries[-RECENT_MEMORY_LIMIT:] + additions[-RECENT_MEMORY_LIMIT:]
        messages = request(known, start, end, carry)
        if estimate_tokens(messages) > min(MAX_BATCH_TOKENS, max_prompt) and batch_end > start:
            batch = extract(
                profile, provider_factory, session, npc, request(known, start, batch_end, carry), start, batch_end,
                carry, known_ids, log, language=language, unused_players=unused_players, collecting=collecting,
            )
            additions.extend(batch.additions)
            yield batch
            carry, start = max(joined_at, batch_end - MEMORY_CARRY_MESSAGES), batch_end
            known = known_entries[-RECENT_MEMORY_LIMIT:] + additions[-RECENT_MEMORY_LIMIT:]
            messages = request(known, start, end, carry)
        if estimate_tokens(messages) > max_prompt and carry < start:
            carry = start
            messages = request(known, start, end, carry)
        if estimate_tokens(messages) > max_prompt:
            raise AppError("error.memory_profile.context_too_small", status_code=422)
        batch_end = end
    known = known_entries[-RECENT_MEMORY_LIMIT:] + additions[-RECENT_MEMORY_LIMIT:]
    yield extract(
        profile, provider_factory, session, npc, request(known, start, batch_end, carry), start, batch_end, carry,
        known_ids, log, language=language, unused_players=unused_players, collecting=collecting,
    )


def extract(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider], session: Session, npc: str,
    messages: list[ChatMessage], start: int, end: int, carry: int, known_ids: set[str], log: MemoryLog,
    *, language: Language, unused_players: re.Pattern[str] | None = None, collecting: bool = False,
) -> BatchResult:
    numbers = narrator_message_numbers(session, start, end)
    if not numbers:
        return BatchResult(end=end, additions=[], rejected=0)
    schema = deepcopy(ANALYSIS_SCHEMA)
    schema["properties"]["proposals"]["maxItems"] = COLLECTION_MAX_PROPOSALS if collecting else MAX_PROPOSALS
    schema["$defs"]["MemoryProposal"]["properties"]["evidence"]["maxItems"] = 1
    schema["$defs"]["MemoryEvidence"]["properties"]["message_number"]["enum"] = numbers

    def batch_log(record: dict[str, Any]) -> None:
        log({"messages": [start + 1, end], "context_from": carry + 1, **record})

    entries, rejections = verified_entries(
        profile, provider_factory, messages, schema, session, npc, start, end, batch_log, 1, unused_players=unused_players,
        collecting=collecting, known_ids=known_ids,
    )
    if not entries and rejections:
        issue = next((error for error in rejections if not isinstance(error, UnsupportedMemory)), rejections[0])
        correction = "\n" + prompt_text("check.retry", language, correction=issue.correction(language, npc))
        retry = [{"role": "system", "content": messages[0]["content"] + correction}, messages[1]]
        entries, remaining = verified_entries(
            profile, provider_factory, retry, schema, session, npc, start, end, batch_log, 2,
            unused_players=unused_players, collecting=collecting, known_ids=known_ids,
        )
        if entries or remaining:
            rejections = remaining
    additions = []
    for entry in entries:
        if entry.id not in known_ids:
            additions.append(entry)
            known_ids.add(entry.id)
    return BatchResult(end=end, additions=additions, rejected=len(rejections))


def verified_entries(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider],
    messages: list[ChatMessage], schema: dict,
    session: Session, npc: str, start: int, end: int, log: MemoryLog, attempt: int,
    *, unused_players: re.Pattern[str] | None = None, collecting: bool = False, known_ids: Collection[str] = (),
) -> tuple[list[MemoryEntry], list[UnverifiedMemory]]:
    """Return the proposals whose evidence checks out and the errors of those rejected.

    While collecting training data, proposals that fail only heuristic checks are returned flagged, and those past
    MAX_PROPOSALS are flagged with proposal_limit. The log marks as known the proposals that repeat a memory already
    in the archive, which the caller drops.
    """
    result = generate_with_output_retry(profile, provider_factory, messages, schema=schema)
    outcomes: list[dict[str, Any]] = []
    try:
        if result.done_reason == "length":
            raise ProviderError("error.memory_profile.truncated")
        try:
            analysis = MemoryAnalysis.model_validate_json(result.content)
        except ValidationError as error:
            if attempt > 1:
                raise ProviderError(UNREADABLE_ANALYSIS) from error
            return [], [UnverifiedMemory("The Memory model returned no readable proposals.", check="unreadable")]
        entries: list[MemoryEntry] = []
        rejections: list[UnverifiedMemory] = []
        for position, proposal in enumerate(analysis.proposals):
            outcome: dict[str, Any] = {"id": memory_id(proposal.text), "text": proposal.text}
            try:
                flags = []
                if unused_players and unused_players.search(name_key(f"{proposal.text} {proposal.source}")):
                    unused = HeuristicMemory(
                        "The memory names another player character absent from the scene.", check="unused_player",
                    )
                    if not collecting:
                        raise unused
                    flags.append(unused.check)
                entry = validate_proposal(proposal, session, npc, start, end, collecting=collecting)
                if entry.flagged_by:
                    flags.append(entry.flagged_by)
                if position >= MAX_PROPOSALS:
                    flags.append("proposal_limit")
                entry.flagged_by = flags[0] if flags else None
                entries.append(entry)
                if entry.id in known_ids:
                    outcomes.append({**outcome, "outcome": "known"})
                elif entry.flagged_by:
                    outcomes.append({**outcome, "outcome": "flagged", "check": entry.flagged_by})
                else:
                    outcomes.append({**outcome, "outcome": "accepted"})
            except UnverifiedMemory as error:
                rejections.append(error)
                outcomes.append({**outcome, "outcome": "rejected", "check": error.check, "reason": str(error)})
        return entries, rejections
    finally:
        log({
            "attempt": attempt, "done_reason": result.done_reason, "response": result.content, "proposals": outcomes,
            "prompt": messages, "schema": schema,
        })
