from app.i18n import AppError
from app.memories.models import EntryStatus, MemoryArchive, MemoryEntry


def find_entry(archive: MemoryArchive, entry_id: str) -> MemoryEntry:
    entry = next((entry for entry in archive.entries if entry.id == entry_id), None)
    if entry is None:
        raise AppError("error.memories.not_found", status_code=404)
    return entry


def change_status(archive: MemoryArchive, entry: MemoryEntry, status: EntryStatus) -> None:
    """Move a memory to a new status; a merge archives its sources while approved and restores them otherwise."""
    if entry.status == "dismissed":
        raise AppError("error.proposal.dismissed", status_code=409)
    if status == "archived" and entry.status != "approved":
        raise AppError("error.memories.archive_only_approved", status_code=409)
    if status == "archived" and entry.pinned:
        raise AppError("error.memories.unpin_before_archive", status_code=409)
    if entry.status == "archived" and status != "approved":
        raise AppError("error.memories.archived_restore_only", status_code=409)
    sources = [source for source in archive.entries if source.id in entry.merged_from]
    if status == "approved" and entry.merged_from and entry.status == "pending":
        if len(sources) != len(entry.merged_from) or any(source.status != "approved" for source in sources):
            raise AppError("error.memories.merge_source_not_approved", status_code=409)
        # The pin moves with the text: to the merge on approval, back to its sources on undo.
        entry.pinned = any(source.pinned for source in sources)
        for source in sources:
            source.status, source.archive_reason, source.pinned = "archived", None, False
    if entry.status == "approved" and status in ("pending", "dismissed"):
        for source in sources:
            if source.status == "archived":
                source.status = "approved"
                source.pinned = entry.pinned
    entry.status = status
    entry.archive_reason = None
    if status != "approved":
        entry.pinned = False
