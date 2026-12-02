from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.core.models import Session, Slug, scene_character
from app.core.storage import Project, intro, without_title
from app.core.tasks import CLAIMS
from app.i18n import AppError, Language
from app.llm.memory_log import append_memory_log
from app.llm.provider import ChatProvider, GameProfile, MemoryVoice
from app.memories.analysis import analyze
from app.memories.archive import ARCHIVE_LOCK, read_archive, read_memories, save_archive, scene_view
from app.memories.batches import MemoryLog
from app.memories.checks import plain_source, unused_player_names
from app.memories.models import MemoryAnalysisResult
from app.memories.prompts import memory_instructions
from app.memories.recall import recall
from app.memories.unify import unify_memories
from app.training.collection import append_proposals, instructions_hash
from app.world.knowledge import known_reputation, prior_knowledge, public_face


def analysis_stop(session: Session, character: Slug, joined_at: int, message_limit: int | None) -> int:
    """Where the analysis ends: after the last narrator reply the NPC was present for, within the limit."""
    end = len(session.messages) if message_limit is None else min(message_limit, len(session.messages))
    end = min(end, session.character_exits.get(character, end))
    return next((index for index in range(end, joined_at, -1)
                 if session.messages[index - 1].role == "assistant"), joined_at)


def scene_changed(latest: Session, session: Session, character: Slug, joined_at: int, stop: int) -> bool:
    """Whether the scene changed in a way that makes the running analysis stale."""
    return (
        latest.campaign != session.campaign
        or character not in latest.characters
        or latest.character_starts.get(character, 0) != joined_at
        or latest.character_exits.get(character) != session.character_exits.get(character)
        or latest.messages[:stop] != session.messages[:stop]
    )


def analysis_log(
    project: Project, session_id: Slug, npc: str, character: Slug, profile: GameProfile, voice: MemoryVoice,
    instructions: str, collecting: bool,
) -> MemoryLog:
    """Write each model call to the memory log and, while collecting training data, to the training proposals."""
    def log(record: dict[str, Any]) -> None:
        header = {"time": datetime.now(UTC).isoformat(timespec="seconds"), "session": session_id,
                  "npc": npc, "model": profile.model, **({"voice": voice} if voice == "first" else {})}
        prompt, schema = record.pop("prompt", None), record.pop("schema", None)
        append_memory_log(project, {**header, **record})
        if collecting:
            append_proposals(project, {
                **header, "character": character, "instructions_hash": instructions_hash(instructions),
                **record, "prompt": prompt, "schema": schema,
            })

    return log


def analyze_scene_memories(
    project: Project, session_id: Slug, profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider],
    *, language: Language, character: Slug | None = None, message_limit: int | None = None, collecting: bool = False,
    voice: MemoryVoice = "third",
) -> MemoryAnalysisResult:
    """Analyze the scene turns not yet reviewed for the NPC's memories, saving after each batch.

    In the first voice the NPC recalls its whole presence in the first person; otherwise the model analyzes the
    turns from outside, batch by batch. While collecting training data, each attempt also goes to the training
    proposals with its full prompt.
    """
    session = project.read(session_id)
    character = scene_character(session, character)
    if character is None:
        return MemoryAnalysisResult()
    joined_at = session.character_starts.get(character, 0)
    key = ("memory-analysis", session_id, character)
    with CLAIMS.claim(key, session.campaign, "error.memories.analysis_running"):
        with ARCHIVE_LOCK:
            state = read_memories(project, session, character)
        stop = analysis_stop(session, character, joined_at, message_limit)
        if stop <= max(joined_at, state.analyzed_messages):
            return MemoryAnalysisResult(**state.model_dump())
        npc = project.npc_name(session, character)
        player_name = project.player_name(session)
        try:
            location = " › ".join(project.scene_location_names(session))
        except FileNotFoundError:
            location = session.location or ""
        other_characters = [
            other for other in session.characters
            if other != character and session.character_starts.get(other, 0) < stop
            and session.character_exits.get(other, stop) > joined_at
        ]
        others = [project.npc_name(session, other) for other in other_characters]
        knower = public_face(project, session.world, "characters", character)
        instructions = memory_instructions(language, voice)
        unused_players = unused_player_names(project, session, player_name, joined_at, stop, state.entries)

        authors = project.scene_authors(session)
        if authors is not None:
            authors = {**authors, character: f"{npc} (questo PNG)"}
        log = analysis_log(project, session_id, npc, character, profile, voice, instructions, collecting)

        checkpoint = state.analyzed_messages
        rejected = 0
        added: set[str] = set()
        shared = {
            "instructions": instructions, "player_name": player_name, "location": location, "others": others,
            "joined_at": joined_at, "unused_players": unused_players,
            "exit_message": session.character_exits.get(character),
            "player_reputation": known_reputation(project, session.world, knower, session.player),
            "npc_intro": intro(without_title(project.card_body(session.world, "characters", character))),
            "authors": authors,
            "prior_knowledge": prior_knowledge(project, session.world, knower, other_characters),
        }
        batches = (
            recall(session, npc, state, stop, profile, provider_factory, log, language=language, **shared)
            if voice == "first"
            else analyze(
                session, npc, state, stop, profile, provider_factory, log, language=language, collecting=collecting,
                **shared,
            )
        )
        for batch in batches:
            with ARCHIVE_LOCK:
                latest = project.read(session_id)
                if scene_changed(latest, session, character, joined_at, stop):
                    raise AppError("error.memories.scene_changed", status_code=409)
                current = read_archive(project, latest, character)
                if current.analyzed.get(session_id, 0) != checkpoint:
                    raise AppError("error.memories.scene_changed", status_code=409)
                known_ids = {entry.id for entry in current.entries}
                fresh = [entry for entry in batch.additions if entry.id not in known_ids]
                for entry in fresh:
                    plain_source(entry, latest, language)
                current.entries.extend(fresh)
                added.update(entry.id for entry in fresh)
                current.analyzed[session_id] = checkpoint = batch.end
                save_archive(project, latest, current, character)
            rejected += batch.rejected
        rejected += unify_memories(
            project, latest, npc, added, profile, provider_factory, character,
            player_name=player_name, language=language, unused_players=unused_players, collecting=collecting,
            voice=voice,
        )
        with ARCHIVE_LOCK:
            current = read_archive(project, latest, character)
        return MemoryAnalysisResult(**scene_view(current, latest).model_dump(), rejected_proposals=rejected)
