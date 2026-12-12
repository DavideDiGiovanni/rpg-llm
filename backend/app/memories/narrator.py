import logging
from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from functools import cached_property
from itertools import zip_longest

from app.core.models import ProjectDataError, Session, Slug
from app.core.prompts import prompt_text
from app.core.storage import Project
from app.core.story_time import StoryDate
from app.i18n import Language
from app.llm.tokens import fill_budget
from app.memories.archive import current_profile, faded, memory_markdown, read_scene_archive
from app.memories.models import MemoryEntry, ProfileVersion
from app.scenes.focus import SceneFocus, content_words, scene_focus
from app.world.aliases import campaign_people, read_aliases


logger = logging.getLogger(__name__)
# Story days within which a memory enters whole even when it is not about the scene.
RECENT_DAYS = 7
# A memory is about the scene when it shares this many content words with the last messages, among the words that
# at most COMMON_SHARE of the character's memories use, or MIN_COMMON of them: the others say nothing distinctive.
SHARED_WORDS = 2
COMMON_SHARE = 0.2
MIN_COMMON = 2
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
    # The ids of the memories proposed from the scene just closed and not reviewed yet.
    provisional: frozenset[str] = frozenset()

    @cached_property
    def scene_words(self) -> frozenset[str]:
        """The content words of the last messages that few of the character's memories use."""
        counts = Counter(word for entry in self.memories for word in content_words(entry.text))
        common = max(MIN_COMMON, len(self.memories) * COMMON_SHARE)
        return frozenset(word for word in self.focus.words if counts[word] <= common)

    def about_scene(self, entry: MemoryEntry) -> bool:
        """Whether a memory names who or where the scene is about, or shares its distinctive words."""
        return self.focus.mentions(entry.text) or len(content_words(entry.text) & self.scene_words) >= SHARED_WORDS

    def rank(self, item: ContextItem) -> int:
        if isinstance(item, str):
            return 0
        if isinstance(item, ProfileVersion):
            return 1 if self.focus.mentions(item.person) else 4
        if item.pinned:
            return 1
        if item.id in self.provisional:
            return 2
        if item.id in self.faded:
            return 8
        if self.focus.names_someone(item.text):
            return 2
        if len(content_words(item.text) & self.scene_words) >= SHARED_WORDS:
            return 3
        # Off-screen memories from before their intensity was asked carry indelible by default.
        if item.intensity == "indelible" and item.origin != "offscreen":
            return 4
        if item.intensity == "strong":
            return 5
        # The location's name only orders the light memories: many of them name the town.
        return 6 if self.focus.mentions(item.text) else 7

    def detailed(self, entry: MemoryEntry) -> bool:
        """Whether a memory may enter whole, room allowing: pinned, about the scene or recent."""
        if entry.id in self.faded:
            return False
        recent = self.today is not None and entry.story_date is not None and (
            self.today.ordinal - entry.story_date.ordinal <= RECENT_DAYS
        )
        return entry.pinned or recent or self.about_scene(entry)

    def candidates(self) -> list[ContextItem]:
        items: list[ContextItem] = [*self.profile, *reversed(self.memories)]
        return [*items, self.notes] if self.notes else items

    def render(self, items: list[ContextItem], expanded: Collection[Slug] = ()) -> str:
        """The items, each memory as its short line unless pinned or in expanded."""
        ids = {item.id for item in items if not isinstance(item, str)}
        sections = []
        if ids:
            entries = [
                entry if (entry.pinned and entry.id not in self.faded) or entry.id in expanded
                else entry.model_copy(update={"text": entry.line})
                for entry in self.memories if entry.id in ids
            ]
            sections.append(memory_markdown(
                self.name, [version for version in self.profile if version.id in ids],
                [entry for entry in entries if entry.id not in self.provisional], self.language, self.today,
                [entry for entry in entries if entry.id in self.provisional],
            ))
        if self.notes and self.notes in items:
            sections.append(f"{prompt_text('memories.notes', self.language, npc=self.name)}\n\n{self.notes}")
        return "\n\n".join(sections)


def last_closed_scene(project: Project, session: Session) -> Slug | None:
    """The campaign's scene closed last before this one, if any."""
    closed = [
        summary for summary in project.summaries()
        if summary.campaign == session.campaign and summary.closed and summary.id != session.id
    ]
    return max(closed, key=lambda summary: summary.updated_at).id if closed else None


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
    previous = last_closed_scene(project, session)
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
        # What the character proposed to remember of the scene just closed enters until reviewed: with Save and
        # continue the next scene starts before the review.
        provisional = [
            entry for entry in archive.entries
            if entry.status == "pending" and entry.session == previous and not entry.merged_from and entry.id not in exclude
        ]
        profile = [version for version in current_profile(archive) if version.id not in exclude]
        contexts.append(CharacterContext(
            npc, profile, [*remembered, *provisional], notes,
            scene_focus(project, session, location, npc, character, people=people), language, session.date,
            frozenset(entry.id for entry in remembered if faded(entry, session.date)),
            frozenset(entry.id for entry in provisional),
        ))

    candidates = [sorted(context.candidates(), key=context.rank) for context in contexts]
    required: list[tuple[int, ContextItem]] = []
    if len(contexts) == 1:
        # The solo prompt has always included the current profile and handwritten notes in full.
        required = [(0, item) for item in candidates[0] if contexts[0].rank(item) == 0]
        candidates[0] = [item for item in candidates[0] if contexts[0].rank(item) != 0]

    def render(items: list[tuple[int, ContextItem]], expanded: Collection[Slug] = ()) -> str:
        selected = [*required, *items]
        sections = [context.render([item for owner, item in selected if owner == index], expanded)
                    for index, context in enumerate(contexts)]
        return "\n\n".join(section for section in sections if section)

    # Interleave candidates of equal priority, so a long archive cannot take every slot in a priority tier.
    interleaved = [(owner, item) for row in zip_longest(*candidates) for owner, item in enumerate(row)
                   if item is not None]
    interleaved.sort(key=lambda pair: contexts[pair[0]].rank(pair[1]))
    # First as many memories as fit as their short line, then, by priority, the details of those that may have them.
    chosen = fill_budget(interleaved, render, budget)
    expandable = [
        item.id for owner, item in [*required, *chosen]
        if isinstance(item, MemoryEntry) and item.line != item.text and contexts[owner].detailed(item)
    ]
    expanded = fill_budget(expandable, lambda ids: render(chosen, ids), budget)
    ids = frozenset(item.id for _owner, item in [*required, *chosen] if not isinstance(item, str))
    return MemorySelection(render(chosen, expanded), ids)
