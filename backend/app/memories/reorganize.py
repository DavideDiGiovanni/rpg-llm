from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.core.models import Slug, scene_character
from app.core.prompts import prompt_rules
from app.core.storage import Project
from app.core.tasks import CLAIMS
from app.i18n import Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, joined_traits, read_scene_archive, save_archive, scene_view
from app.memories.models import MemoryAnalysisResult, MemoryArchive, MemoryEntry, MemorySource, MemoryText, memory_id
from app.memories.prompts import memory_style, voice_source


REORGANIZE_LIMIT = 40
# End scene reorganizes the memories on its own once the NPC has more approved, unpinned memories than this,
# and again only after AUTOMATIC_NEW_MEMORIES more: each run costs 15-40 s and proposes merges to review.
AUTOMATIC_THRESHOLD = 30
AUTOMATIC_NEW_MEMORIES = 15
MAX_MERGES = 8
MAX_ARCHIVES = 10


class ReorganizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # From End scene: reorganize only past the automatic threshold.
    automatic: bool = False


class MergeProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numbers: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=2, max_length=3)]
    text: MemoryText
    source: MemorySource


class ArchiveProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: Annotated[int, Field(strict=True, gt=0)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=200)]


class ReorganizeAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    merges: Annotated[list[MergeProposal], Field(max_length=MAX_MERGES)]
    archives: Annotated[list[ArchiveProposal], Field(max_length=MAX_ARCHIVES)]

    @field_validator("merges", "archives", mode="before")
    @classmethod
    def keep_the_first(cls, proposals: Any, info: Any) -> Any:
        """A reply with a few proposals too many keeps the first ones instead of being lost whole."""
        limit = MAX_MERGES if info.field_name == "merges" else MAX_ARCHIVES
        return proposals[:limit] if isinstance(proposals, list) else proposals


REORGANIZE_SCHEMA = ReorganizeAnalysis.model_json_schema()


def reorganize_candidates(archive: MemoryArchive) -> list[MemoryEntry]:
    """The most recent approved memories the model may merge or archive, in chronological order."""
    merging = {
        source for entry in archive.entries if entry.status == "pending" for source in entry.merged_from
    }
    candidates = [
        entry for entry in archive.entries
        if entry.status == "approved" and not entry.pinned and entry.archive_reason is None and entry.id not in merging
    ]
    return candidates[-REORGANIZE_LIMIT:]


def unpinned_memories(archive: MemoryArchive) -> list[Slug]:
    return [entry.id for entry in archive.entries if entry.status == "approved" and not entry.pinned]


def reorganization_due(archive: MemoryArchive) -> bool:
    """Whether End scene reorganizes on its own: past the threshold, with enough memories the last run did not see."""
    unpinned = unpinned_memories(archive)
    seen = set(archive.reorganize_seen)
    return len(unpinned) > AUTOMATIC_THRESHOLD and sum(memory not in seen for memory in unpinned) >= AUTOMATIC_NEW_MEMORIES


def reorganize_messages(
    npc: str, candidates: list[MemoryEntry], language: Language, style: str, voice: dict[str, str],
) -> list[ChatMessage]:
    sources = {
        "npc": npc,
        **voice,
        "memories": [
            {"number": number, "text": entry.text, "source": entry.source, "intensity": entry.intensity}
            for number, entry in enumerate(candidates, start=1)
        ],
    }
    return json_request(f"{prompt_rules('memory_reorganize', language)}\n{style}", sources)


def apply_proposals(
    analysis: ReorganizeAnalysis, candidates: list[MemoryEntry], archive: MemoryArchive, session_id: Slug,
) -> list[dict[str, Any]]:
    """Add the valid proposals to the archive and return the outcome of each one."""
    by_id = {entry.id: entry for entry in archive.entries}
    dismissed = {frozenset(entry.merged_from) for entry in archive.entries if entry.status == "dismissed" and entry.merged_from}
    used: set[int] = set()
    outcomes: list[dict[str, Any]] = []

    def unavailable(numbers: list[int]) -> str | None:
        if len(set(numbers)) != len(numbers) or any(number > len(candidates) for number in numbers):
            return "Invalid memory numbers."
        if used & set(numbers):
            return "Memory already used in another proposal."
        if any(by_id[candidates[number - 1].id].status != "approved" for number in numbers):
            return "Memory no longer approved."
        return None

    for merge in analysis.merges:
        reason = unavailable(merge.numbers)
        if reason is None and memory_id(merge.text) in by_id:
            reason = "Text identical to an existing memory."
        if reason is None and frozenset(candidates[number - 1].id for number in merge.numbers) in dismissed:
            reason = "The player dismissed this merge before."
        if reason:
            outcomes.append({"kind": "merge", "numbers": merge.numbers, "outcome": "rejected", "reason": reason})
            continue
        used.update(merge.numbers)
        sources = [candidates[number - 1] for number in merge.numbers]
        entry = MemoryEntry(
            id=memory_id(merge.text), text=merge.text, source=merge.source, evidence=[], session=session_id,
            message_numbers=[], origin="merge", merged_from=[source.id for source in sources], voice="first",
            **joined_traits(sources),
        )
        archive.entries.append(entry)
        by_id[entry.id] = entry
        outcomes.append({"kind": "merge", "numbers": merge.numbers, "outcome": "accepted", "id": entry.id})
    for proposal in analysis.archives:
        reason = unavailable([proposal.number])
        if reason:
            outcomes.append({"kind": "archive", "numbers": [proposal.number], "outcome": "rejected", "reason": reason})
            continue
        used.add(proposal.number)
        archived = by_id[candidates[proposal.number - 1].id]
        archived.status, archived.archive_reason = "archived", proposal.reason
        outcomes.append({"kind": "archive", "numbers": [proposal.number], "outcome": "accepted", "id": archived.id})
    return outcomes


def reorganize_memories(
    project: Project, read_settings: Callable[[], Settings], provider_factory: Callable[[GameProfile], ChatProvider],
    session_id: Slug, character: Slug | None, *, automatic: bool = False,
) -> MemoryAnalysisResult:
    """Propose merges and archivings of the character's memories; automatic, only when a reorganization is due."""
    session = project.read(session_id)
    character = scene_character(session, character)
    if character is None:
        return MemoryAnalysisResult()
    key = ("reorganize", session.campaign, character)
    with CLAIMS.claim(key, session.campaign, "error.reorganize.running"):
        with ARCHIVE_LOCK:
            session = project.read(session_id)
            archive = read_scene_archive(project, session, character)
        candidates = reorganize_candidates(archive)
        if len(candidates) < 2 or (automatic and not reorganization_due(archive)):
            return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
        seen = unpinned_memories(archive)
        npc = project.npc_name(session, character)
        settings = read_settings()
        messages = reorganize_messages(
            npc, candidates, settings.language, memory_style(settings.language), voice_source(project, session, character),
        )
        analysis, record = ask_structured(
            project, provider_factory, settings.memory, messages, REORGANIZE_SCHEMA,
            ReorganizeAnalysis, {"task": "reorganize", "session": session_id, "npc": npc, "character": character},
            shorten_language=settings.language, collecting=settings.memory_data_collection,
        )
        with ARCHIVE_LOCK:
            latest = read_scene_archive(project, session, character)
            outcomes = apply_proposals(analysis, candidates, latest, session_id)
            record_analysis(project, {**record, "proposals": outcomes}, collecting=settings.memory_data_collection)
            latest.reorganize_seen = list(dict.fromkeys([*latest.reorganize_seen, *seen]))
            save_archive(project, session.cards, character, latest)
        rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
        archived = sum(outcome["kind"] == "archive" and outcome["outcome"] == "accepted" for outcome in outcomes)
        return MemoryAnalysisResult(
            **scene_view(latest, session).model_dump(), rejected_proposals=rejected, archived=archived,
        )


def reorganize_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/reorganize")

    @router.post("/analyze")
    def propose_reorganization(
        session_id: Slug, request: ReorganizeRequest | None = None, character: Slug | None = None,
    ) -> MemoryAnalysisResult:
        automatic = bool(request and request.automatic)
        return reorganize_memories(project, read_settings, provider_factory, session_id, character, automatic=automatic)

    return router
