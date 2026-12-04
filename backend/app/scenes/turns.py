"""Scenes in turns: the prompts of the narrator's and the NPCs' turns and the pass marker of an NPC."""

import re
from dataclasses import dataclass
from functools import partial
from typing import Literal

from app.core.cards import Relation
from app.core.models import ProjectDataError, Session, Slug, Verbosity
from app.core.names import name_key, plain
from app.core.prompts import prompt_rules, prompt_text
from app.core.storage import CastKind, Project, without_title
from app.i18n import Language
from app.llm.provider import Settings
from app.llm.tokens import text_tokens
from app.memories.archive import current_profile, faded, read_archive, sentence
from app.memories.models import MemoryEntry, ProfileVersion
from app.memories.narrator import memory_context
from app.world.aliases import PersonView, alias_pattern, campaign_people, read_aliases
from app.world.knowledge import PublicFace, known_text, public_face


# An NPC with nothing to add, or who leaves the scene, opens its reply with a marker, in either prompt language.
TURN_MARKER = re.compile(r"^\s*\[(PASSA|PASS|ESCO|LEAVE)\]\s*", re.IGNORECASE)
TurnMarker = Literal["pass", "leave"]
# The name label the transcript puts before each turn, which a model may copy at the start of its own.
TURN_LABEL = re.compile(r"^\s*\[[^\[\]\n]{1,60}\]\s*")
# The memories an NPC's turn holds about each person present, at most.
SHARED_MEMORIES = 5


def split_marker(text: str) -> tuple[str, TurnMarker | None]:
    """The text of an NPC turn without its opening marker, and whether the NPC passed or left the scene.

    A name label copied from the transcript goes too, also before a marker: «[Lia] [PASSA] …».
    """
    if not TURN_MARKER.match(text):
        text = TURN_LABEL.sub("", text, count=1)
    found = TURN_MARKER.match(text)
    if found is None:
        return text.strip(), None
    marker: TurnMarker = "pass" if found.group(1).upper() in ("PASSA", "PASS") else "leave"
    return text[found.end():].strip(), marker


def narrator_turns_section(project: Project, language: Language, names: list[str]) -> str:
    """What the narrator's prompt adds in a scene in turns, naming the characters who play their own turns."""
    section = f"{prompt_text('turns.heading', language)}\n{prompt_rules('narrator_turns', language)}"
    if names:
        section += "\n" + prompt_text("turns.cast", language, names=", ".join(names))
        section += " " + prompt_text("turns.portraits", language)
    return section


def present_people(session: Session) -> list[tuple[CastKind, Slug]]:
    """The characters who play their own turns and are in the scene: the player character, when present, is one of
    them like any other."""
    people: list[tuple[CastKind, Slug]] = [("characters", character) for character in session.present_characters()]
    if session.player_in_scene:
        people.append(("players", session.player))
    return people


def character_system(project: Project, session: Session, settings: Settings) -> str:
    """The part of an NPC's prompt shared by every NPC of the scene: rules, setting, who is present, how they look
    and the moment.

    It holds nothing of a single NPC, so the transcript that follows it is read again from the model's cache.
    """
    text = partial(prompt_text, language=settings.language)
    people = present_people(session)
    names = [person_name(project, session, kind, slug) for kind, slug in people]
    presence = "\n".join([text("turns.present"), *(text("turns.character", name=name) for name in names)])
    looks = [
        f"## {name}\n{look}" for name, (kind, slug) in zip(names, people, strict=True)
        if (look := project.appearance(session, kind, slug))
    ]
    sections = [
        prompt_rules("character_turn", settings.language, length=text(f"length.character.{settings.verbosity}")),
        *project.setting_sections(session, settings.language),
        presence,
    ]
    if looks:
        sections.append("\n\n".join([text("turns.appearance"), *looks]))
    if moment := project.moment_section(session, settings.language):
        sections.append(moment)
    return "\n\n".join(sections)


def person_name(project: Project, session: Session, kind: CastKind, slug: Slug) -> str:
    return project.npc_name(session, slug) if kind == "characters" else project.player_name(session)


@dataclass(frozen=True)
class KnownSources:
    """What an NPC brings into a scene about the others: its campaign relationships, its card's, its memories."""

    profile: list[ProfileVersion]
    relations: list[Relation]
    memories: list[MemoryEntry]
    people: list[PersonView]


def person_block(
    project: Project, session: Session, knower: PublicFace, kind: CastKind, slug: Slug, known: KnownSources,
    language: Language,
) -> tuple[str, set[Slug]]:
    """What the NPC knows of one person present, and the ids of the profile sections and memories it used.

    The relationship is the campaign's, then the card's, else what the NPC has heard; then the memories that name the
    person, pinned first and then the most recent.
    """
    name = person_name(project, session, kind, slug)
    aliases = next(
        (person.aliases for person in known.people if person.card and (person.card.kind, person.card.id) == (kind, slug)),
        [name],
    )
    keys = {name_key(alias) for alias in aliases}
    lines, used = [f"## {name}"], set()
    relation = next((relation for relation in known.relations if relation.card == (kind, slug)), None)
    if version := next((version for version in known.profile if name_key(version.person or "") in keys), None):
        lines.append(prompt_text("turns.relation", language, text=version.text))
        used.add(version.id)
        # Without a bond of its own, the campaign relationship keeps the bond of the card, such as a role.
        if bond := version.bond or (relation.bond if relation else ""):
            lines.append(prompt_text("turns.bond", language, bond=bond))
    elif relation:
        lines.append(prompt_text("turns.relation", language, text=project.relation_line(session.cards, relation)))
    elif heard := known_text(knower, public_face(project, session.cards, kind, slug)):
        lines.append(prompt_text("turns.heard", language, text=heard))
    else:
        lines.append(prompt_text("turns.unknown", language))
    pattern = alias_pattern(list(keys))
    naming = [entry for entry in reversed(known.memories) if pattern and pattern.search(plain(entry.text))]
    shared = sorted(naming, key=lambda entry: not entry.pinned)[:SHARED_MEMORIES]
    if shared:
        lines += [prompt_text("turns.shared", language), *(f"- {sentence(entry.text)}" for entry in shared)]
        used.update(entry.id for entry in shared)
    return "\n".join(lines), used


def who_is_here(project: Project, session: Session, character: Slug, language: Language) -> tuple[str, set[Slug]]:
    """The NPC's section on each other person present, and the ids of the profile sections and memories it holds."""
    archive = read_archive(project, session, character)
    known = KnownSources(
        profile=[version for version in current_profile(archive) if version.person is not None],
        relations=project.card_data(session.cards, "characters", character).relations,
        memories=[entry for entry in archive.entries if entry.status == "approved" and not faded(entry, session.date)],
        people=campaign_people(project, session.cards, read_aliases(project, session.world, session.campaign)),
    )
    knower = public_face(project, session.cards, "characters", character)
    others = [person for person in present_people(session) if person != ("characters", character)]
    blocks, used = [], set()
    for kind, slug in others:
        block, ids = person_block(project, session, knower, kind, slug, known, language)
        blocks.append(block)
        used |= ids
    if any(entry.voice == "first" for entry in known.memories if entry.id in used):
        blocks.append(prompt_text("memories.first_person", language, npc=project.npc_name(session, character)))
    return "\n\n".join([prompt_text("turns.here", language), *blocks]), used


def character_memories(project: Project, session: Session, character: Slug, settings: Settings) -> str:
    """What the NPC knows of who is here, then the rest of its profile and memories, under one budget: the only
    memories its prompt receives."""
    budget = min(1024, settings.game.options.num_ctx // 10)
    try:
        here, used = who_is_here(project, session, character, settings.language)
    except (ProjectDataError, OSError):
        here, used = "", set()
    try:
        rest = memory_context(
            project, session, max(0, budget - text_tokens(here)), settings.language, [character], exclude=used,
        )
    except (ProjectDataError, OSError):
        rest = ""
    return "\n\n".join(section for section in (here, rest) if section)


def character_turn(
    project: Project, session: Session, character: Slug, memories: str, language: Language, *, leaving: bool = False,
    verbosity: Verbosity = "balanced",
) -> str:
    """The last part of an NPC's prompt: who it is, its card, what it knows of who is here, its profile and memories,
    and the request for its turn.

    When leaving, the turn is the NPC's exit from the scene. A length other than balanced is recalled in the request
    itself: as a separate last line, it made local models answer like a transcript line, with their name label.
    """
    name = project.npc_name(session, character)
    sections = [
        prompt_text("turns.yours", language, name=name),
        without_title(project.card(session.cards, "characters", character, language)),
    ]
    if memories:
        sections.append(memories)
    if leaving:
        sections.append(prompt_rules("turn_leaving", language, name=name))
    else:
        sections.append(prompt_text("turns.write", language, name=name))
    if verbosity != "balanced":
        sections[-1] += " " + prompt_text(f"length.reminder.character.{verbosity}", language)
    return "\n\n".join(sections)
