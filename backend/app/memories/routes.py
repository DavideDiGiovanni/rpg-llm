from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, status
from pydantic import BaseModel

from app.core.models import Campaign, Slug, scene_character
from app.core.schemas import MarkdownText
from app.core.storage import Project
from app.i18n import AppError
from app.llm.provider import ChatProvider, GameProfile, Settings
from app.llm.tokens import text_tokens
from app.memories.archive import (
    ARCHIVE_LOCK,
    archive_markdown,
    archive_view,
    locked_archive,
    read_archive,
    read_memories,
    read_scene_archive,
    save_archive,
    scene_view,
)
from app.memories.edits import (
    add_memory,
    add_profile_version,
    delete_memory,
    delete_profile_section,
    edit_text,
    keep_or_archive,
    manual_memory,
    record_archiving,
    record_review,
    set_pinned,
)
from app.memories.models import (
    EntryReview,
    ManualMemory,
    ManualProfile,
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryEdit,
    MemoryState,
    PinRequest,
)
from app.memories.review import change_status, find_entry
from app.memories.scene_analysis import analyze_scene_memories
from app.scenes.turns import character_memory_selection
from app.training.collection import append_review
from app.world.aliases import add_placeholder


class KeptStatus(BaseModel):
    """Archive an approved memory, or restore an archived one."""

    status: Literal["approved", "archived"]


def memories_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories")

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
        archive = read_scene_archive(project, session, character)
        return MarkdownText(markdown=archive_markdown(project, session.cards, character, archive, read_settings().language))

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
                save_archive(project, session.cards, character, archive)
                settings = read_settings()
                reason = review.reason if review.status == "dismissed" else None
                record_review(project, settings, entry, character, review.status, reason)
                if "archived" in (previous, review.status):
                    record_archiving(project, settings, entry, character, review.status)
            return scene_view(archive, session)

    @router.post("/manual")
    def add_manual_memory(session_id: Slug, memory: ManualMemory, character: Slug | None = None) -> MemoryState:
        if memory.message is None:
            raise AppError("error.memories.manual_message", status_code=422)
        if memory.quote is None:
            raise AppError("error.memories.manual_quote", status_code=422)
        with locked_archive(project, session_id, character) as (session, character, archive):
            entry = manual_memory(memory, character, session, session.date)
            add_memory(archive, entry)
            save_archive(project, session.cards, character, archive)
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
            if set_pinned(archive, entry_id, request.pinned):
                save_archive(project, session.cards, character, archive)
            return scene_view(archive, session)

    @router.put("/{entry_id}/text")
    def edit_memory(session_id: Slug, entry_id: Slug, edit: MemoryEdit, character: Slug | None = None) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            entry = edit_text(archive, entry_id, edit)
            if entry is not None:
                save_archive(project, session.cards, character, archive)
                record_review(project, read_settings(), entry, character, "edited")
            return scene_view(archive, session)

    return router


class PromptMemories(BaseModel):
    """What of a character's profile and memories enters its turns in the campaign's open scene."""

    session: Slug
    present: bool
    budget: int
    tokens: int
    ids: list[str]


def campaign_memories_router(project: Project, read_settings: Callable[[], Settings]) -> APIRouter:
    """The memories and profile of any character of a campaign, the one played included, with or without a scene.

    Pending proposals are reviewed in the scene: here memories are only edited, pinned, archived, deleted and added.
    """
    router = APIRouter(prefix="/api/campaigns/{campaign_id}/characters/{character}/memories")

    @contextmanager
    def campaign_archive(campaign_id: Slug, character: Slug) -> Iterator[tuple[Campaign, MemoryArchive]]:
        with ARCHIVE_LOCK:
            campaign = project.campaign(campaign_id)
            if not project.card_path(campaign.cards, character).is_file():
                raise AppError("error.portrait.owner_not_found", status_code=404)
            yield campaign, read_archive(project, campaign.cards, character)

    def view(campaign: Campaign, archive: MemoryArchive) -> MemoryState:
        return archive_view(archive, project.today(campaign))

    def saved(campaign: Campaign, character: Slug, archive: MemoryArchive) -> MemoryState:
        save_archive(project, campaign.cards, character, archive)
        return view(campaign, archive)

    @router.get("")
    def get_memories(campaign_id: Slug, character: Slug) -> MemoryState:
        with campaign_archive(campaign_id, character) as (campaign, archive):
            return view(campaign, archive)

    @router.get("/prompt")
    def prompt_memories(campaign_id: Slug, character: Slug) -> PromptMemories | None:
        """The profile sections and memories the character's next turn receives in the open scene, if there is one.

        A character outside the scene gets what it would receive entering it now.
        """
        with campaign_archive(campaign_id, character) as (campaign, _archive):
            open_scene = project.open_scene(campaign.id)
        if open_scene is None:
            return None
        scene = project.read(open_scene.id)
        selection = character_memory_selection(project, scene, character, read_settings())
        return PromptMemories(
            session=scene.id, present=character in scene.present_characters(), budget=selection.budget,
            tokens=text_tokens(selection.text), ids=sorted(selection.ids),
        )

    @router.put("/{entry_id}/text")
    def edit_memory(campaign_id: Slug, character: Slug, entry_id: Slug, edit: MemoryEdit) -> MemoryState:
        with campaign_archive(campaign_id, character) as (campaign, archive):
            entry = edit_text(archive, entry_id, edit)
            if entry is None:
                return view(campaign, archive)
            state = saved(campaign, character, archive)
            record_review(project, read_settings(), entry, character, "edited")
            return state

    @router.put("/{entry_id}/pin")
    def pin_memory(campaign_id: Slug, character: Slug, entry_id: Slug, request: PinRequest) -> MemoryState:
        with campaign_archive(campaign_id, character) as (campaign, archive):
            if set_pinned(archive, entry_id, request.pinned):
                return saved(campaign, character, archive)
            return view(campaign, archive)

    @router.put("/{entry_id}")
    def archive_memory(campaign_id: Slug, character: Slug, entry_id: Slug, request: KeptStatus) -> MemoryState:
        with campaign_archive(campaign_id, character) as (campaign, archive):
            entry = keep_or_archive(archive, entry_id, request.status == "archived")
            if entry is None:
                return view(campaign, archive)
            state = saved(campaign, character, archive)
            record_archiving(project, read_settings(), entry, character, request.status)
            return state

    @router.delete("/{entry_id}")
    def remove_memory(campaign_id: Slug, character: Slug, entry_id: Slug) -> MemoryState:
        with campaign_archive(campaign_id, character) as (campaign, archive):
            delete_memory(archive, entry_id)
            return saved(campaign, character, archive)

    @router.post("/manual", status_code=status.HTTP_201_CREATED)
    def add_manual_memory(campaign_id: Slug, character: Slug, memory: ManualMemory) -> MemoryState:
        if memory.quote is not None:
            raise AppError("error.memories.manual_quote", status_code=422)
        with campaign_archive(campaign_id, character) as (campaign, archive):
            scene = None
            if memory.session is not None:
                scene = project.read(memory.session)
                if scene.campaign != campaign.id:
                    raise AppError("error.scene.not_found", status_code=404)
            add_memory(archive, manual_memory(memory, character, scene, project.today(campaign)))
            return saved(campaign, character, archive)

    @router.post("/profile/manual", status_code=status.HTTP_201_CREATED)
    def add_profile(campaign_id: Slug, character: Slug, edit: ManualProfile) -> MemoryState:
        with campaign_archive(campaign_id, character) as (campaign, archive):
            add_profile_version(archive, edit.person, edit.text, edit.bond)
            state = saved(campaign, character, archive)
        if edit.person:
            add_placeholder(project, campaign.world, campaign.id, edit.person)
        return state

    @router.delete("/profile/sections")
    def remove_profile_section(campaign_id: Slug, character: Slug, person: str | None = None) -> MemoryState:
        with campaign_archive(campaign_id, character) as (campaign, archive):
            delete_profile_section(archive, person or None)
            return saved(campaign, character, archive)

    return router
