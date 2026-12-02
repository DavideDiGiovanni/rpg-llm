from collections.abc import Callable

from fastapi import APIRouter

from app.core.models import Slug, scene_character
from app.core.schemas import MarkdownText
from app.core.storage import Project
from app.i18n import AppError
from app.llm.provider import ChatProvider, GameProfile, Settings
from app.memories.archive import (
    ARCHIVE_LOCK,
    archive_markdown,
    locked_archive,
    read_archive,
    read_memories,
    save_archive,
    scene_view,
)
from app.memories.models import (
    EntryReview,
    ManualMemory,
    MemoryAnalysisResult,
    MemoryEdit,
    MemoryEntry,
    MemoryEvidence,
    MemoryState,
    PinRequest,
    memory_id,
)
from app.memories.review import change_status, find_entry
from app.memories.scene_analysis import analyze_scene_memories
from app.scenes.transcript import STORED_QUOTE_LENGTH, locate_quote
from app.training.collection import DismissReason, append_review


def memories_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories")

    def record_review(
        entry: MemoryEntry, character: Slug, decision: str, reason: DismissReason | None = None,
    ) -> None:
        """Write a tester's review of a proposal from the memory analysis, or of a merge, while collecting training data.

        A merge comes from Improve memories or Reorganize memories; the analysis proposals carry no task.
        """
        if entry.origin not in ("scene", "merge") or not read_settings().memory_data_collection:
            return
        task = {"task": "merge"} if entry.origin == "merge" else {}
        append_review(
            project, session=entry.session, character=character, entry_id=entry.id, by="tester", decision=decision, **task,
            reason=reason, model_text=entry.proposed_text or entry.text, text=entry.text, source=entry.source,
            intensity=entry.intensity, flagged_by=entry.flagged_by,
        )

    @router.get("")
    def get_memories(session_id: Slug, character: Slug | None = None) -> MemoryState:
        session = project.read(session_id)
        return read_memories(project, session, scene_character(session, character))

    @router.get("/markdown")
    def get_memory_markdown(session_id: Slug, character: Slug | None = None) -> MarkdownText:
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MarkdownText(markdown="")
        archive = read_archive(project, session, character)
        return MarkdownText(markdown=archive_markdown(project, session, archive, read_settings().language, character))

    @router.post("/analyze")
    def analyze_memories(session_id: Slug, character: Slug | None = None) -> MemoryAnalysisResult:
        settings = read_settings()
        return analyze_scene_memories(
            project, session_id, settings.memory, provider_factory, language=settings.language, character=character,
            collecting=settings.memory_data_collection, voice=settings.memory_voice,
        )

    @router.put("/{entry_id}")
    def review_memory(
        session_id: Slug, entry_id: Slug, review: EntryReview, character: Slug | None = None,
    ) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            entry = find_entry(archive, entry_id)
            expected = review.expected
            if expected is not None and not entry.matches_content(expected):
                raise AppError("error.proposal.changed", status_code=409)
            if entry.status != review.status:
                if review.only_pending and entry.status != "pending":
                    raise AppError("error.memories.already_reviewed", status_code=409)
                previous = entry.status
                change_status(archive, entry, review.status)
                save_archive(project, session, archive, character)
                record_review(entry, character, review.status, review.reason if review.status == "dismissed" else None)
                if "archived" in (previous, review.status) and read_settings().memory_data_collection:
                    # Archiving and restoring settle the archivings proposed by Reorganize memories.
                    append_review(
                        project, session=entry.session, character=character, entry_id=entry.id, by="tester",
                        decision=review.status, task="archive",
                    )
            return scene_view(archive, session)

    @router.post("/manual")
    def add_memory(session_id: Slug, memory: ManualMemory, character: Slug | None = None) -> MemoryState:
        with ARCHIVE_LOCK:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            start = session.character_starts.get(character, 0)
            end = session.character_exits.get(character, len(session.messages))
            if not start <= memory.message < end or not session.messages[memory.message].narrated:
                raise AppError("error.memories.manual_message", status_code=422)
            passage = locate_quote(memory.quote, session.messages[memory.message].content)
            if passage is None:
                raise AppError("error.memories.manual_quote", status_code=422)
            archive = read_archive(project, session, character)
            entry = MemoryEntry(
                text=memory.text, source=memory.source, intensity=memory.intensity,
                evidence=[MemoryEvidence(message_number=memory.message + 1, quote=passage[:STORED_QUOTE_LENGTH])],
                id=memory_id(memory.text), session=session.id, message_numbers=[memory.message + 1],
                story_date=session.date_at(memory.message + 1), origin="manual", status="approved",
            )
            if any(existing.id == entry.id for existing in archive.entries):
                raise AppError("error.memories.manual_duplicate", status_code=409)
            archive.entries.append(entry)
            save_archive(project, session, archive, character)
            if read_settings().memory_data_collection:
                append_review(
                    project, session=session.id, character=character, entry_id=entry.id, by="tester",
                    decision="added", message_number=memory.message + 1, quote=entry.evidence[0].quote,
                    text=entry.text, source=entry.source, intensity=entry.intensity,
                )
            return scene_view(archive, session)

    @router.put("/{entry_id}/pin")
    def pin_memory(
        session_id: Slug, entry_id: Slug, request: PinRequest, character: Slug | None = None,
    ) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            entry = find_entry(archive, entry_id)
            if entry.status != "approved":
                raise AppError("error.memories.pin_only_approved", status_code=409)
            if entry.pinned != request.pinned:
                entry.pinned = request.pinned
                save_archive(project, session, archive, character)
            return scene_view(archive, session)

    @router.put("/{entry_id}/text")
    def edit_memory(session_id: Slug, entry_id: Slug, edit: MemoryEdit, character: Slug | None = None) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            entry = find_entry(archive, entry_id)
            if edit.only_pending and entry.status != "pending":
                raise AppError("error.proposal.not_pending", status_code=409)
            if entry.status == "dismissed":
                raise AppError("error.proposal.dismissed", status_code=409)
            if edit.expected is not None and not (entry.matches_content(edit.expected) or entry.matches_content(edit)):
                raise AppError("error.proposal.changed", status_code=409)
            changed = False
            if (entry.text, entry.source) != (edit.text, edit.source):
                entry.proposed_text = entry.proposed_text or entry.text
                entry.text, entry.source = edit.text, edit.source
                changed = True
            if edit.intensity is not None and edit.intensity != entry.intensity:
                entry.intensity = edit.intensity
                changed = True
            if changed:
                entry.edited_by_hand = True
                save_archive(project, session, archive, character)
                record_review(entry, character, "edited")
            return scene_view(archive, session)

    return router
