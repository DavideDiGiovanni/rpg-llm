from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.core.models import ProjectDataError, Session, Slug, scene_character
from app.core.prompts import prompt_rules
from app.core.storage import Project
from app.core.tasks import CLAIMS
from app.i18n import Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, read_scene_archive, save_archive, scene_view
from app.memories.models import (
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryEntry,
    MemorySource,
    MemoryText,
    rewrite_entry,
)
from app.memories.prompts import memory_style, voice_source


REWRITE_LIMIT = 12
CONTEXT_CHARACTERS = 500


class RewriteProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: Annotated[int, Field(strict=True, gt=0)]
    text: MemoryText
    source: MemorySource


class RewriteAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rewrites: Annotated[list[RewriteProposal], Field(max_length=REWRITE_LIMIT)]


REWRITE_SCHEMA = RewriteAnalysis.model_json_schema()


def previous_context(
    scenes: dict[str, Session | None], project: Project, entry: MemoryEntry, character: Slug | None,
) -> str:
    """The story message before the cited one, labelled with its author: it often says who spoke."""
    if entry.session not in scenes:
        try:
            scenes[entry.session] = project.read(entry.session)
        except (OSError, ProjectDataError):
            scenes[entry.session] = None
    scene = scenes[entry.session]
    cited = entry.evidence[0].message_number - 1
    if scene is None or not 0 < cited <= len(scene.messages):
        return ""
    first = scene.character_starts.get(character, 0) if character is not None else 0
    index = next((index for index in range(cited - 1, first - 1, -1) if scene.messages[index].in_story), None)
    if index is None:
        return ""
    message = scene.messages[index]
    content = message.content[:CONTEXT_CHARACTERS]
    if message.author:
        return f"[{project.scene_authors(scene).get(message.author, message.author)}] {content}"
    return content


def rewrite_messages(
    project: Project, npc: str, archive: MemoryArchive, character: Slug | None = None, *, language: Language,
    style: str = "", voice: dict[str, str] | None = None,
) -> tuple[list[ChatMessage], list[MemoryEntry]]:
    """Build the request and return the memories in the order the model sees them, numbered from 1."""
    examined = set(archive.rewrite_examined)
    proposed = {source for entry in archive.entries if entry.status == "pending" for source in entry.merged_from}
    candidates = [
        entry for entry in archive.entries
        if entry.status == "approved" and entry.evidence and entry.id not in examined | proposed
    ][-REWRITE_LIMIT:]
    scenes: dict[str, Session | None] = {}
    sources = {
        "npc": npc,
        **(voice or {}),
        "memories": [
            {"number": number, "text": entry.text, "source": entry.source,
             "quote": entry.evidence[0].quote,
             "previous_message": previous_context(scenes, project, entry, character)}
            for number, entry in enumerate(candidates, start=1)
        ],
    }
    messages: list[ChatMessage] = json_request(f"{prompt_rules('memory_rewrite', language)}\n{style}", sources)
    return messages, candidates


def rewrites_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/rewrites")

    @router.post("/analyze")
    def propose_rewrites(session_id: Slug, character: Slug | None = None) -> MemoryAnalysisResult:
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MemoryAnalysisResult()
        key = ("rewrites", session.campaign, character)
        with CLAIMS.claim(key, session.campaign, "error.rewrites.running"):
            with ARCHIVE_LOCK:
                session = project.read(session_id)
                archive = read_scene_archive(project, session, character)
            npc = project.npc_name(session, character)
            settings = read_settings()
            profile = settings.memory
            messages, candidates = rewrite_messages(
                project, npc, archive, character, language=settings.language,
                style=memory_style(settings.language),
                voice=voice_source(project, session, character) if character else None,
            )
            if not candidates:
                return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
            analysis, record = ask_structured(
                project, provider_factory, profile, messages, REWRITE_SCHEMA, RewriteAnalysis,
                {"task": "rewrite", "session": session_id, "npc": npc, "character": character},
                shorten_language=settings.language, collecting=settings.memory_data_collection,
            )
            proposals = {proposal.number: proposal for proposal in analysis.rewrites}
            outcomes = []
            with ARCHIVE_LOCK:
                latest = read_scene_archive(project, session, character)
                by_id = {entry.id: entry for entry in latest.entries}
                for number, proposal in proposals.items():
                    entry = by_id.get(candidates[number - 1].id) if number <= len(candidates) else None
                    if entry is None or entry.status != "approved":
                        outcomes.append({"number": number, "outcome": "rejected", "reason": "Memory not available."})
                    elif (entry.text, entry.source) == (proposal.text, proposal.source):
                        outcomes.append({"number": number, "outcome": "rejected", "reason": "Text unchanged."})
                    else:
                        rewrite = rewrite_entry(entry, proposal.text, proposal.source)
                        if rewrite.id not in by_id:
                            latest.entries.append(rewrite)
                        outcomes.append({"number": number, "outcome": "accepted", "id": rewrite.id})
                latest.rewrite_examined = list(dict.fromkeys(
                    [*latest.rewrite_examined, *(candidate.id for candidate in candidates)]
                ))
                record_analysis(project, {**record, "proposals": outcomes}, collecting=settings.memory_data_collection)
                save_archive(project, session.cards, character, latest)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)

    return router
