from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Any

from pydantic import ValidationError

from app.core.models import ProjectDataError, Session, SessionSummary, Slug, scene_character
from app.core.storage import Project, write_atomically
from app.core.story_time import StoryDate
from app.memories.models import INTENSITIES, MemoryArchive, MemoryEntry, MemoryState, ProfileVersion


# Story days after which an unpinned memory of this intensity leaves the narrator's context.
FADE_DAYS = {"light": 30, "strong": 120}
# Guards every read-modify-write of a memory archive, from memory analysis and profile updates alike.
ARCHIVE_LOCK = RLock()
MEMORY_FILE = "memories.json"
# The approved memories as Markdown, regenerated from MEMORY_FILE.
MEMORY_PAGE = "memories.md"
GENERATED_NOTICE = "<!-- Generato dall'app dalle memorie approvate. Scrivi gli appunti in notes.md. -->"


def memory_dir(project: Project, session: SessionSummary, character: Slug | None = None) -> Path:
    path = project.npc_campaign_dir(session, character).resolve()
    if not path.is_relative_to(project.root):
        raise ProjectDataError("error.memories.outside_project")
    return path


def read_archive(project: Project, session: Session, character: Slug | None = None) -> MemoryArchive:
    path = memory_dir(project, session, character) / MEMORY_FILE
    try:
        archive = MemoryArchive.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return MemoryArchive()
    except (ValidationError, UnicodeError) as error:
        raise ProjectDataError("error.memories.unreadable_file", path=f"{path.parent.name}/{path.name}") from error
    if archive.analyzed.get(session.id, 0) > len(session.messages):
        raise ProjectDataError("error.memories.ahead_of_scene")
    return archive


@contextmanager
def locked_archive(
    project: Project, session_id: Slug, character: Slug | None,
) -> Iterator[tuple[Session, Slug, MemoryArchive]]:
    """The scene, its required character and that NPC's archive, read under ARCHIVE_LOCK."""
    with ARCHIVE_LOCK:
        session = project.read(session_id)
        character = scene_character(session, character, required=True)
        yield session, character, read_archive(project, session, character)


def scene_view(archive: MemoryArchive, session: SessionSummary) -> MemoryState:
    return MemoryState(
        analyzed_messages=archive.analyzed.get(session.id, 0), entries=archive.entries, profile=archive.profile,
        faded=[entry.id for entry in archive.entries if entry.status == "approved" and faded(entry, session.date)],
    )


def faded(entry: MemoryEntry, today: StoryDate | None) -> bool:
    """Whether a memory has faded by the given story date: light and strong memories fade unless pinned."""
    days = FADE_DAYS.get(entry.intensity)
    if entry.pinned or days is None or today is None or entry.story_date is None:
        return False
    return today.ordinal - entry.story_date.ordinal > days


def joined_traits(entries: list[MemoryEntry]) -> dict[str, Any]:
    """The intensity and date of a memory joining others: the strongest intensity and the most recent date."""
    dates = [entry.story_date for entry in entries if entry.story_date is not None]
    return {
        "intensity": max((entry.intensity for entry in entries), key=INTENSITIES.index),
        "story_date": max(dates, key=lambda date: date.position) if dates else None,
    }


def read_memories(project: Project, session: Session, character: Slug | None = None) -> MemoryState:
    if character is None and session.character is None:
        return MemoryState()
    return scene_view(read_archive(project, session, character), session)


def save_archive(
    project: Project, session: SessionSummary, archive: MemoryArchive, character: Slug | None = None,
) -> None:
    """Save the archive and regenerate memories.md from the approved entries."""
    folder = memory_dir(project, session, character)
    write_atomically(project.root, folder / MEMORY_FILE, (archive.model_dump_json(indent=2) + "\n").encode("utf-8"))
    markdown = f"{GENERATED_NOTICE}\n\n{archive_markdown(project, session, archive, character)}\n"
    write_atomically(project.root, folder / MEMORY_PAGE, markdown.encode("utf-8"))


def archive_markdown(
    project: Project, session: SessionSummary, archive: MemoryArchive, character: Slug | None = None,
) -> str:
    """The text of memories.md: the profile in force and every approved memory."""
    npc = project.npc_name(session, character)
    approved = [entry for entry in archive.entries if entry.status == "approved"]
    return memory_markdown(npc, current_profile(archive), approved)


def current_profile(archive: MemoryArchive) -> list[ProfileVersion]:
    """The version in force for each section: who the NPC is now first, then people by name."""
    current: dict[str | None, ProfileVersion] = {}
    for version in archive.profile:
        if version.status == "approved":
            current[version.person] = version
    return sorted(current.values(), key=lambda version: (version.person is not None, (version.person or "").casefold()))


def sentence(text: str) -> str:
    text = text.strip()
    return text if text[-1] in ".!?…»\"" else f"{text}."


def memory_markdown(npc: str, profile: list[ProfileVersion], entries: list[MemoryEntry]) -> str:
    lines = [
        f"# Memorie di {npc}",
        "",
        f"Ricordi e opinioni soggettivi di {npc} in questa campagna; gli altri personaggi conoscono soltanto "
        "ciò che hanno appreso. Quando il profilo contrasta con la scheda di base, vale il profilo.",
    ]
    if any(item.voice == "first" for item in [*profile, *entries]):
        lines += ["", f"Le parti in prima persona le ha scritte {npc}: «io» è {npc}."]
    now = [version for version in profile if version.person is None]
    if now:
        lines += ["", "## Chi è ora", "", now[0].text]
    people = [version for version in profile if version.person is not None]
    if people:
        lines += ["", "## Cosa pensa di…"]
        for version in people:
            lines += ["", f"### {version.person}", "", version.text]
    # One plain sentence per memory: sources stay in the archive and in the review panel.
    pinned = [sentence(entry.text) for entry in entries if entry.pinned]
    others = [sentence(entry.text) for entry in entries if not entry.pinned]
    if pinned:
        lines += ["", "## Ricordi importanti", "", *pinned]
    if others or not pinned:
        lines += ["", "## Ricordi", "", *(others or ["Nessun ricordo approvato."])]
    return "\n".join(lines)
