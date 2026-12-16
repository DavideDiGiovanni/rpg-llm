from collections.abc import Callable
from typing import Any

from app.core.models import Session, Slug
from app.core.prompts import prompt_rules
from app.core.storage import Project
from app.i18n import Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatProvider, GameProfile
from app.llm.repetitions import ask_repetitions, check_repetitions
from app.memories.archive import ARCHIVE_LOCK, joined_traits, read_scene_archive, save_archive
from app.memories.checks import plain_source
from app.memories.models import MemoryEntry, MemoryRepetition, MemoryUnification
from app.memories.prompts import memory_style, voice_source
from app.training.collection import append_review


UNIFY_SCHEMA = MemoryUnification.model_json_schema()
# One pass joins pairs only: three versions of a fact take two.
UNIFY_PASSES = 3


def repetition_problem(
    repetition: MemoryRepetition, original: MemoryEntry, target: MemoryEntry,
    proposal: MemoryEntry | None, earlier_entry: MemoryEntry | None,
) -> str | None:
    """The reason not to apply a repetition to the entries as they are now, or None.

    original and target are the entries the model saw; proposal and earlier_entry are their current versions.
    """
    if (not proposal or not earlier_entry or proposal.status != "pending" or earlier_entry.status != target.status
            or not proposal.matches_content(original) or not earlier_entry.matches_content(target)):
        return "The item changed in the meantime."
    integration = repetition.outcome == "integration"
    if proposal.edited_by_hand or (integration and earlier_entry.status == "pending" and earlier_entry.edited_by_hand):
        return "A proposal was edited by hand."
    if not integration:
        return None
    if not (repetition.text and repetition.source):
        return "Integration without text or source."
    if earlier_entry.pinned:
        return "The earlier memory is pinned."
    if (earlier_entry.status == "pending" and earlier_entry.session != proposal.session
            and (proposal.evidence or proposal.message_numbers)):
        return "The pending proposals have evidence in different scenes."
    return None


def reword(entry: MemoryEntry, text: str, source: str) -> None:
    """Give the memory a new wording by the model, in the first person, keeping the first one as proposed_text."""
    entry.proposed_text = entry.proposed_text or entry.text
    entry.text, entry.source = text, source
    entry.voice = "first"


def take_traits(entry: MemoryEntry, entries: list[MemoryEntry]) -> None:
    for field, value in joined_traits(entries).items():
        setattr(entry, field, value)


def unify_memories(
    project: Project, session: Session, npc: str, new_ids: set[str], profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], character: Slug,
    *, language: Language, collecting: bool = False,
) -> int:
    """Discard or join the new proposals that repeat an earlier memory, and return how many were discarded.

    A pass pairs each memory with one other at most, so the pass is repeated, up to UNIFY_PASSES times, while it still
    changes something: three versions of one fact need two passes. When the model fails, the proposals stay as the
    analysis produced them. While collecting training data, each discard or join is a review event made by the app.
    """
    discarded = 0
    for _ in range(UNIFY_PASSES):
        pass_discarded, changed = unify_pass(
            project, session, npc, new_ids, profile, provider_factory, character, language=language,
            collecting=collecting,
        )
        discarded += pass_discarded
        if not changed:
            break
    return discarded


def unify_pass(
    project: Project, session: Session, npc: str, new_ids: set[str], profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], character: Slug,
    *, language: Language, collecting: bool,
) -> tuple[int, bool]:
    """One pass: how many new proposals were discarded, and whether any repetition was applied."""
    with ARCHIVE_LOCK:
        archive = read_scene_archive(project, session, character)
    # A joined proposal stands for the approved memories it replaces: they must not be compared with it again.
    replaced = {earlier for entry in archive.entries if entry.status == "pending" for earlier in entry.merged_from}
    archive.entries = [entry for entry in archive.entries if entry.id not in replaced]
    scene_numbers: dict[str, int] = {}

    def describe(entry: MemoryEntry) -> dict[str, Any]:
        item: dict[str, Any] = {"text": entry.text}
        if entry.origin in ("scene", "manual") and entry.message_numbers:
            item["scene"] = scene_numbers.setdefault(entry.session, len(scene_numbers) + 1)
            item["messages"] = entry.message_numbers
        return item

    unification = ask_repetitions(
        project, provider_factory, profile, archive.entries, new_ids,
        f"{prompt_rules('memory_unify', language)}\n{memory_style(language)}",
        {"npc": npc, **voice_source(project, session, character)},
        UNIFY_SCHEMA, MemoryUnification, {"task": "unify", "session": session.id, "npc": npc, "character": character},
        describe=describe, collecting=collecting,
    )
    if unification is None:
        return 0, False
    items = unification.items
    discarded = 0
    outcomes: list[dict[str, Any]] = []
    app_events: list[dict[str, Any]] = []
    with ARCHIVE_LOCK:
        latest = read_scene_archive(project, session, character)
        by_id = {entry.id: entry for entry in latest.entries}
        reasons = check_repetitions(unification.reply.repetitions, len(items), unification.first_new)
        for repetition, reason in zip(unification.reply.repetitions, reasons):
            if reason is None:
                original, target = items[repetition.new - 1], items[repetition.earlier - 1]
                proposal, earlier_entry = by_id.get(original.id), by_id.get(target.id)
                reason = repetition_problem(repetition, original, target, proposal, earlier_entry)
            if reason:
                outcomes.append({"numbers": [repetition.new, repetition.earlier], "outcome": "rejected", "reason": reason})
                continue
            if collecting:
                app_events.append({
                    "entry_id": proposal.id, "decision": "dismissed" if repetition.outcome == "duplicate" else "edited",
                    "reason": "duplicate" if repetition.outcome == "duplicate" else "integration",
                    "target": earlier_entry.id, "text": repetition.text,
                })
            if repetition.outcome == "duplicate":
                proposal.status = "dismissed"
                discarded += 1
            elif earlier_entry.status == "pending":
                reword(earlier_entry, repetition.text, repetition.source)
                quotes = earlier_entry.evidence + proposal.evidence
                if earlier_entry.session == proposal.session:
                    quotes = list({(evidence.message_number, evidence.quote): evidence for evidence in quotes}.values())
                earlier_entry.evidence = quotes[:3]
                earlier_entry.message_numbers = sorted({*earlier_entry.message_numbers, *proposal.message_numbers})
                take_traits(earlier_entry, [earlier_entry, proposal])
                plain_source(earlier_entry, session, language)
                proposal.status = "dismissed"
                discarded += 1
            else:
                reword(proposal, repetition.text, repetition.source)
                proposal.merged_from = [earlier_entry.id]
                take_traits(proposal, [earlier_entry, proposal])
                plain_source(proposal, session, language)
            outcomes.append({"numbers": [repetition.new, repetition.earlier], "kind": repetition.outcome,
                             "outcome": "accepted"})
        if any(outcome["outcome"] == "accepted" for outcome in outcomes):
            save_archive(project, session.cards, character, latest)
    record_analysis(project, {**unification.record, "proposals": outcomes}, collecting=collecting)
    for event in app_events:
        append_review(project, session=session.id, character=character, by="app", **event)
    return discarded, any(outcome["outcome"] == "accepted" for outcome in outcomes)
