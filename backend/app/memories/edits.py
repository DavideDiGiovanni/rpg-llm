"""Changes by hand to a character's memories and profile, shared by the routes of a scene and of a campaign.

Each change works on an archive read under ARCHIVE_LOCK and leaves saving it to the caller.
"""

from datetime import UTC, datetime

from app.core.models import Session, Slug
from app.core.storage import Project
from app.core.story_time import StoryDate
from app.i18n import AppError
from app.llm.provider import Settings
from app.memories.models import (
    ManualMemory,
    MemoryArchive,
    MemoryEdit,
    MemoryEntry,
    MemoryEvidence,
    ProfileVersion,
    memory_id,
    profile_version_id,
)
from app.memories.review import change_status, find_entry
from app.scenes.transcript import STORED_QUOTE_LENGTH, locate_quote
from app.training.collection import DismissReason, append_review


def record_review(
    project: Project, settings: Settings, entry: MemoryEntry, character: Slug, decision: str,
    reason: DismissReason | None = None,
) -> None:
    """Write a tester's review of a proposal from the memory analysis, or of a merge, while collecting training data.

    A merge comes from Improve memories or Reorganize memories; the analysis proposals carry no task.
    """
    if entry.origin not in ("scene", "merge") or not settings.memory_data_collection:
        return
    task = {"task": "merge"} if entry.origin == "merge" else {}
    append_review(
        project, session=entry.session, character=character, entry_id=entry.id, by="tester", decision=decision, **task,
        reason=reason, model_text=entry.proposed_text or entry.text, text=entry.text, source=entry.source,
        intensity=entry.intensity, flagged_by=entry.flagged_by,
    )


def record_archiving(project: Project, settings: Settings, entry: MemoryEntry, character: Slug, decision: str) -> None:
    """Archiving and restoring settle the archivings proposed by Reorganize memories."""
    if settings.memory_data_collection:
        append_review(
            project, session=entry.session, character=character, entry_id=entry.id, by="tester", decision=decision,
            task="archive",
        )


def edit_text(archive: MemoryArchive, entry_id: Slug, edit: MemoryEdit) -> MemoryEntry | None:
    """Rewrite a memory by hand; return it when something changed."""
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
        # The short line was the model's for the former text.
        entry.gist = None
        changed = True
    if edit.intensity is not None and edit.intensity != entry.intensity:
        entry.intensity = edit.intensity
        changed = True
    if changed:
        entry.edited_by_hand = True
    return entry if changed else None


def set_pinned(archive: MemoryArchive, entry_id: Slug, pinned: bool) -> bool:
    """Pin or unpin an approved memory; return whether it changed."""
    entry = find_entry(archive, entry_id)
    if entry.status != "approved":
        raise AppError("error.memories.pin_only_approved", status_code=409)
    changed = entry.pinned != pinned
    entry.pinned = pinned
    return changed


def keep_or_archive(archive: MemoryArchive, entry_id: Slug, archived: bool) -> MemoryEntry | None:
    """Archive an approved memory or restore an archived one; return it when its status changed."""
    entry = find_entry(archive, entry_id)
    if entry.status not in ("approved", "archived"):
        raise AppError("error.memories.not_kept", status_code=409)
    status = "archived" if archived else "approved"
    if entry.status == status:
        return None
    change_status(archive, entry, status)
    return entry


def delete_memory(archive: MemoryArchive, entry_id: Slug) -> None:
    """Remove an approved or archived memory for good, with the sources a merge archived.

    The pending merges that include it can no longer be approved, so they are dismissed. Profile versions keep citing
    it, and the analysis does not propose it again: what it analyzed does not change.
    """
    entry = find_entry(archive, entry_id)
    if entry.status not in ("approved", "archived"):
        raise AppError("error.memories.not_kept", status_code=409)
    removed = {entry.id} | {
        source.id for source in archive.entries if source.id in entry.merged_from and source.status == "archived"
    }
    archive.entries = [kept for kept in archive.entries if kept.id not in removed]
    archive.rewrite_examined = [examined for examined in archive.rewrite_examined if examined not in removed]
    for merge in archive.entries:
        if merge.status == "pending" and removed.intersection(merge.merged_from):
            merge.status = "dismissed"


def manual_memory(
    memory: ManualMemory, character: Slug, scene: Session | None, today: StoryDate | None,
) -> MemoryEntry:
    """A memory written by hand, approved at once.

    In a scene where the character was present it may cite one of their replies, with a quote from it; its date is the
    reply's, else the scene's, else today.
    """
    evidence: list[MemoryEvidence] = []
    numbers: list[int] = []
    date = today
    if scene is not None:
        if character not in scene.characters:
            raise AppError("error.memories.manual_scene", status_code=422)
        date = scene.date or today
        if memory.message is not None:
            start = scene.character_starts.get(character, 0)
            end = scene.character_exits.get(character, len(scene.messages))
            if not start <= memory.message < end or not scene.messages[memory.message].narrated:
                raise AppError("error.memories.manual_message", status_code=422)
            if memory.quote is not None:
                passage = locate_quote(memory.quote, scene.messages[memory.message].content)
                if passage is None:
                    raise AppError("error.memories.manual_quote", status_code=422)
                evidence = [MemoryEvidence(message_number=memory.message + 1, quote=passage[:STORED_QUOTE_LENGTH])]
            numbers = [memory.message + 1]
            date = scene.date_at(memory.message + 1)
    elif memory.message is not None or memory.quote is not None:
        raise AppError("error.memories.manual_message", status_code=422)
    return MemoryEntry(
        text=memory.text, source=memory.source, intensity=memory.intensity, evidence=evidence,
        id=memory_id(memory.text), session=scene.id if scene else None, message_numbers=numbers, story_date=date,
        origin="manual", status="approved",
    )


def add_memory(archive: MemoryArchive, entry: MemoryEntry) -> None:
    if any(existing.id == entry.id for existing in archive.entries):
        raise AppError("error.memories.manual_duplicate", status_code=409)
    archive.entries.append(entry)


def add_profile_version(archive: MemoryArchive, person: str | None, text: str, bond: str) -> None:
    """A section of the profile written by hand, in force at once."""
    now = datetime.now(UTC)
    archive.profile.append(ProfileVersion(
        id=profile_version_id(person, text, f"manual {now.isoformat()}", bond), person=person,
        text=text, bond=(bond or None) if person else None, origin="manual", status="approved",
        created_at=now,
    ))


def delete_profile_section(archive: MemoryArchive, person: str | None) -> None:
    """Remove every version of a section of the profile: who the character is now, or what they think of a person.

    Pending and dismissed versions go too: removing only the one in force would bring back the previous one.
    """
    kept = [version for version in archive.profile if version.person != person]
    if len(kept) == len(archive.profile):
        raise AppError("error.profile.section_not_found", status_code=404)
    archive.profile = kept
