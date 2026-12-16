"""The unify task: the model discards or joins the new memories that repeat another one."""
import hashlib
import time

from app.core.models import scene_character
from app.core.storage import Project, intro, without_title
from app.llm.provider import Settings
from app.memories.archive import read_scene_archive, save_archive
from app.memories.models import MemoryEntry
from app.memories.unify import unify_memories
from bench.common import Attempt, memory_profile, provider_factory
from bench.judge import UNIFY_INSTRUCTIONS, UnifyVerdict


NAME = "unify"
INSTRUCTIONS = UNIFY_INSTRUCTIONS
VERDICT = UnifyVerdict
COMPARED_ONLY: set[str] = set()


def entry(text: str, scene: str, number: int, status: str) -> MemoryEntry:
    return MemoryEntry(
        id=hashlib.sha256(text.encode()).hexdigest(), text=text, source="vissuto in prima persona", evidence=[],
        session=scene, message_numbers=[number], origin="scene", intensity="light", status=status, voice="first",
    )


def remaining(archive_entries: list[MemoryEntry]) -> list[str]:
    """The memories in force after the tidying: a joined proposal stands for the earlier memories it replaces."""
    active = [item for item in archive_entries if item.status in ("pending", "approved")]
    replaced = {earlier for item in active for earlier in item.merged_from}
    return [item.text for item in active if item.id not in replaced]


def attempt(project: Project, settings: Settings, case: dict, model: str | None) -> Attempt:
    """Tidy the case's new memories among its earlier ones and report what is left."""
    session = project.read(case["scene"])
    character = scene_character(session, case["character"])
    earlier = [entry(text, session.id, number, "approved") for number, text in enumerate(case.get("earlier", []), 1)]
    first_new = len(earlier) + 1
    new = [entry(text, session.id, number, "pending") for number, text in enumerate(case["new"], first_new)]
    archive = read_scene_archive(project, session, character)
    archive.entries = [*earlier, *new]
    save_archive(project, session.cards, character, archive)
    npc = project.npc_name(session, character)
    started = time.monotonic()
    unify_memories(
        project, session, npc, {item.id for item in new}, memory_profile(settings, model), provider_factory, character,
        language=settings.language,
    )
    seconds = time.monotonic() - started
    left = remaining(read_scene_archive(project, session, character).entries)
    failures = []
    if case.get("unchanged") and left != [item.text for item in [*earlier, *new]]:
        failures.append("the memories were not distinct, yet they changed")
    if "at_most" in case and len(left) > case["at_most"]:
        failures.append(f"{len(left)} memories left, at most {case['at_most']}")
    sources = {
        "character": npc, "who_the_character_is": intro(without_title(project.card_body(session.cards, character))),
        "earlier_memories": [item.text for item in earlier], "new_memories": [item.text for item in new],
        "memories_left": left, **({"note": case["note"]} if case.get("note") else {}),
    }
    lines = [f"{len(earlier)} earlier + {len(new)} new -> {len(left)} left", *(f"  {text}" for text in left)]
    return Attempt(lines, seconds, failures, sources)
