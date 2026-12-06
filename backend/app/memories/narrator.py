import logging
from collections.abc import Collection
from dataclasses import dataclass
from itertools import zip_longest

from app.core.models import ProjectDataError, Session, Slug
from app.core.prompts import prompt_text
from app.core.storage import Project
from app.core.story_time import StoryDate
from app.i18n import Language
from app.llm.tokens import fill_budget
from app.memories.archive import current_profile, faded, memory_markdown, read_scene_archive
from app.memories.models import MemoryEntry, ProfileVersion
from app.scenes.focus import SceneFocus, scene_focus
from app.world.aliases import campaign_people, read_aliases


logger = logging.getLogger(__name__)
# Story days within which a memory enters whole even when it is not about the scene.
RECENT_DAYS = 7
ContextItem = ProfileVersion | MemoryEntry | str


@dataclass(frozen=True)
class CharacterContext:
    name: str
    profile: list[ProfileVersion]
    memories: list[MemoryEntry]
    notes: str | None
    focus: SceneFocus
    language: Language
    today: StoryDate | None = None
    # The ids of the memories whose detail has faded: only their short line is left.
    faded: frozenset[str] = frozenset()

    def rank(self, item: ContextItem) -> int:
        if isinstance(item, str):
            return 0
        if isinstance(item, ProfileVersion):
            return 1 if self.focus.mentions(item.person) else 3
        if item.pinned:
            return 1
        if item.id in self.faded:
            return 5
        if self.focus.mentions(item.text):
            return 2
        # The line of an indelible memory comes before the others; off-screen ones carry that intensity by default.
        return 3 if item.intensity == "indelible" and item.origin != "offscreen" else 4

    def detailed(self, entry: MemoryEntry) -> bool:
        """Whether a memory enters whole: pinned, about the scene or recent; the others enter as their short line."""
        if entry.id in self.faded:
            return False
        recent = self.today is not None and entry.story_date is not None and (
            self.today.ordinal - entry.story_date.ordinal <= RECENT_DAYS
        )
        return entry.pinned or recent or self.focus.mentions(entry.text)

    def candidates(self) -> list[ContextItem]:
        items: list[ContextItem] = [*self.profile, *reversed(self.memories)]
        return [*items, self.notes] if self.notes else items

    def render(self, items: list[ContextItem]) -> str:
        ids = {item.id for item in items if not isinstance(item, str)}
        sections = []
        if ids:
            entries = [
                entry if self.detailed(entry) else entry.model_copy(update={"text": entry.line})
                for entry in self.memories if entry.id in ids
            ]
            sections.append(memory_markdown(
                self.name, [version for version in self.profile if version.id in ids], entries, self.language,
                self.today,
            ))
        if self.notes and self.notes in items:
            sections.append(f"{prompt_text('memories.notes', self.language, npc=self.name)}\n\n{self.notes}")
        return "\n\n".join(sections)


@dataclass(frozen=True)
class MemorySelection:
    """The memories section of a prompt, and the ids of the profile sections and memories it holds."""

    text: str = ""
    ids: frozenset[str] = frozenset()


def memory_context(
    project: Project, session: Session, budget: int, language: Language, characters: list[Slug] | None = None,
    exclude: Collection[Slug] = (),
) -> str:
    return memory_selection(project, session, budget, language, characters, exclude).text


def memory_selection(
    project: Project, session: Session, budget: int, language: Language, characters: list[Slug] | None = None,
    exclude: Collection[Slug] = (),
) -> MemorySelection:
    """Choose from the distinct archives of the present NPCs, or of the given ones, under one context budget.

    The memories and profile sections in exclude are left out: the prompt already holds them elsewhere.
    """
    if not session.characters:
        return MemorySelection()
    location = ", ".join(project.scene_location_names(session))
    people = campaign_people(project, session.cards, read_aliases(project, session.world, session.campaign))
    contexts = []
    for character in session.present_characters() if characters is None else characters:
        try:
            npc = project.npc_name(session, character)
            archive = read_scene_archive(project, session, character)
            notes = project.npc_notes(session, character)
        except (OSError, ProjectDataError) as error:
            logger.warning("Could not load memories for %s in scene %s. %s", character, session.id, error)
            continue
        # A faded memory keeps its short line, when it has one.
        remembered = [
            entry for entry in archive.entries
            if entry.status == "approved" and entry.id not in exclude and (entry.gist or not faded(entry, session.date))
        ]
        profile = [version for version in current_profile(archive) if version.id not in exclude]
        contexts.append(CharacterContext(
            npc, profile, remembered, notes,
            scene_focus(project, session, location, npc, character, people=people), language, session.date,
            frozenset(entry.id for entry in remembered if faded(entry, session.date)),
        ))

    candidates = [sorted(context.candidates(), key=context.rank) for context in contexts]
    required: list[tuple[int, ContextItem]] = []
    if len(contexts) == 1:
        # The solo prompt has always included the current profile and handwritten notes in full.
        required = [(0, item) for item in candidates[0] if contexts[0].rank(item) == 0]
        candidates[0] = [item for item in candidates[0] if contexts[0].rank(item) != 0]

    def render(items: list[tuple[int, ContextItem]]) -> str:
        selected = [*required, *items]
        sections = [context.render([item for owner, item in selected if owner == index])
                    for index, context in enumerate(contexts)]
        return "\n\n".join(section for section in sections if section)

    # Interleave candidates of equal priority, so a long archive cannot take every slot in a priority tier.
    interleaved = [(owner, item) for row in zip_longest(*candidates) for owner, item in enumerate(row)
                   if item is not None]
    interleaved.sort(key=lambda pair: contexts[pair[0]].rank(pair[1]))
    chosen = fill_budget(interleaved, render, budget)
    ids = frozenset(item.id for _owner, item in [*required, *chosen] if not isinstance(item, str))
    return MemorySelection(render(chosen), ids)
