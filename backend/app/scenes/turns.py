"""Scenes in turns: the prompts of the narrator's and the NPCs' turns and the pass marker of an NPC."""

import re
from dataclasses import dataclass
from functools import partial
from typing import Literal

from app.core.cards import Relation, body_field, split_card
from app.core.models import ProjectDataError, Session, Slug, Verbosity
from app.core.names import name_key, plain
from app.core.prompts import prompt_rules, prompt_text
from app.core.storage import Project, list_text
from app.core.story_time import StoryDate
from app.i18n import Language, translate
from app.llm.provider import Settings
from app.llm.tokens import text_tokens
from app.memories.archive import current_profile, dated, faded, read_scene_archive, time_ago
from app.memories.models import MemoryEntry, ProfileVersion
from app.memories.narrator import MemorySelection, memory_selection
from app.scenes.focus import scene_focus
from app.world.aliases import PersonView, alias_pattern, campaign_people, read_aliases
from app.world.knowledge import PublicFace, known_text, public_face
from app.world.news import scene_news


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


def character_system(project: Project, session: Session, settings: Settings) -> str:
    """The part of an NPC's prompt shared by every NPC of the scene: rules, setting, who is present, how they look
    and the moment.

    It holds nothing of a single NPC, so the transcript that follows it is read again from the model's cache.
    """
    text = partial(prompt_text, language=settings.language)
    people = session.present_characters()
    names = [project.npc_name(session, slug) for slug in people]
    presence = "\n".join([text("turns.present"), *(text("turns.character", name=name) for name in names)])
    looks = [
        f"## {name}\n{look}" for name, slug in zip(names, people, strict=True)
        if (look := project.appearance(session, slug))
    ]
    leave = text("turns.leave") if project.campaign(session.campaign).characters_may_leave else ""
    rules = prompt_rules("character_turn", settings.language, length=text(f"length.character.{settings.verbosity}"), leave=leave)
    sections = [
        re.sub(r"\n{3,}", "\n\n", rules),
        *project.setting_sections(session, settings.language),
        presence,
    ]
    if looks:
        sections.append("\n\n".join([text("turns.appearance"), *looks]))
    if moment := project.moment_section(session, settings.language):
        sections.append(moment)
    return "\n\n".join(sections)


@dataclass(frozen=True)
class KnownSources:
    """What an NPC brings into a scene about the others: its campaign relationships, its card's, its memories."""

    profile: list[ProfileVersion]
    relations: list[Relation]
    memories: list[MemoryEntry]
    people: list[PersonView]


def last_meetings(project: Project, session: Session, character: Slug) -> dict[Slug, tuple[StoryDate, str]]:
    """For each person the character shared an earlier scene of the campaign with, the date and place of the last one."""
    meetings: dict[Slug, tuple[StoryDate, str]] = {}
    for scene in project.summaries():
        if scene.campaign != session.campaign or scene.id == session.id or scene.date is None:
            continue
        if character not in scene.characters:
            continue
        for other in scene.characters:
            if other != character and (other not in meetings or scene.date.position > meetings[other][0].position):
                meetings[other] = (scene.date, project.scene_location_name(scene))
    return meetings


def person_block(
    project: Project, session: Session, knower: PublicFace, slug: Slug, known: KnownSources,
    language: Language, last_met: tuple[StoryDate, str] | None = None,
) -> tuple[str, set[Slug]]:
    """What the NPC knows of one person present, and the ids of the profile sections and memories it used.

    The relationship is the campaign's, then the card's, else what the NPC has heard; then the memories that name the
    person, pinned first and then the most recent.
    """
    name = project.npc_name(session, slug)
    aliases = next((person.aliases for person in known.people if person.card and person.card.id == slug), [name])
    keys = {name_key(alias) for alias in aliases}
    lines, used = [f"## {name}"], set()
    relation = next((relation for relation in known.relations if relation.character == slug), None)
    if version := next((version for version in known.profile if name_key(version.person or "") in keys), None):
        lines.append(prompt_text("turns.relation", language, text=version.text))
        used.add(version.id)
        # Without a bond of its own, the campaign relationship keeps the bond of the card, such as a role.
        if bond := version.bond or (relation.bond if relation else ""):
            lines.append(prompt_text("turns.bond", language, bond=bond))
    elif relation:
        lines.append(prompt_text("turns.relation", language, text=project.relation_line(session.cards, relation)))
    elif heard := known_text(knower, public_face(project, session.cards, slug)):
        lines.append(prompt_text("turns.heard", language, text=heard))
    else:
        lines.append(prompt_text("turns.unknown", language))
    if last_met and session.date:
        date, place = last_met
        lines.append(prompt_text("turns.last_met", language, when=time_ago(date, session.date, language), place=place))
    pattern = alias_pattern(list(keys))
    naming = [entry for entry in reversed(known.memories) if pattern and pattern.search(plain(entry.text))]
    shared = sorted(naming, key=lambda entry: not entry.pinned)[:SHARED_MEMORIES]
    if shared:
        lines += [prompt_text("turns.shared", language), *(f"- {dated(entry, session.date, language)}" for entry in shared)]
        used.update(entry.id for entry in shared)
    return "\n".join(lines), used


def who_is_here(project: Project, session: Session, character: Slug, language: Language) -> tuple[str, set[Slug]]:
    """The NPC's section on each other person present, and the ids of the profile sections and memories it holds."""
    archive = read_scene_archive(project, session, character)
    known = KnownSources(
        profile=[version for version in current_profile(archive) if version.person is not None],
        relations=project.card_data(session.cards, character).relations,
        memories=[entry for entry in archive.entries if entry.status == "approved" and not faded(entry, session.date)],
        people=campaign_people(project, session.cards, read_aliases(project, session.world, session.campaign)),
    )
    knower = public_face(project, session.cards, character)
    others = [slug for slug in session.present_characters() if slug != character]
    meetings = last_meetings(project, session, character) if others else {}
    blocks, used = [], set()
    for slug in others:
        block, ids = person_block(project, session, knower, slug, known, language, meetings.get(slug))
        blocks.append(block)
        used |= ids
    if any(entry.voice == "first" for entry in known.memories if entry.id in used):
        blocks.append(prompt_text("memories.first_person", language, npc=project.npc_name(session, character)))
    if not blocks:
        return "", used
    return "\n\n".join([prompt_text("turns.here", language), *blocks]), used


def who_you_are(project: Project, session: Session, character: Slug, language: Language) -> str:
    """Who the NPC is, from the campaign's card, as one block: presentation, nature, way of speaking, what drives it.

    The appearance of a character present is already among those of the scene, how it is now comes last in the
    prompt, and of its relationships only the people absent are named: those present are in Who is here.
    """
    text = partial(prompt_text, language=language)
    label = partial(translate, language)
    data = project.card_data(session.cards, character)
    _title, intro, sections = split_card(project.card_body(session.cards, character))
    present = session.present_characters()
    lines = [text("turns.who")]
    if intro:
        lines.append(intro)
    lines += [
        f"### {heading}\n{body}" for heading, body in sections
        if body and not (character in present and body_field(heading) == "appearance")
    ]
    traits = [
        text(key, text=value) for key, value in (
            ("turns.strengths", data.strengths), ("turns.weakness", data.weakness), ("turns.speech", data.speech),
        ) if value
    ]
    if data.home:
        traits.append(f"{label('card.home')}: {project.place_name(session.cards, data.home)}")
    if traits:
        lines.append("\n".join(traits))
    drives = [f"{label(key)}: {value}" for key, value in (("card.ambition", data.ambition), ("card.fears", data.fears)) if value]
    if data.tensions:
        drives.append(list_text(label("card.tensions"), data.tensions))
    if drives:
        lines.append("\n".join([text("turns.drives"), *drives]))
    absent = [
        f"{project.person_name(session.cards, relation)} ({relation.bond})" if relation.bond
        else project.person_name(session.cards, relation)
        for relation in data.relations if relation.character not in present
    ]
    if absent:
        lines.append(text("turns.people", people=", ".join(absent)))
    return "\n\n".join(lines)


@dataclass(frozen=True)
class CharacterMemories:
    """The memories part of an NPC's turn, with its budget and the ids of the profile sections and memories it holds."""

    text: str
    ids: frozenset[str]
    budget: int


def character_memories(project: Project, session: Session, character: Slug, settings: Settings) -> str:
    return character_memory_selection(project, session, character, settings).text


def character_memory_selection(
    project: Project, session: Session, character: Slug, settings: Settings,
) -> CharacterMemories:
    """What the NPC knows of who is here, then the rest of its profile and memories, under one budget: the only
    memories its prompt receives."""
    budget = min(1024, settings.game.options.num_ctx // 10)
    try:
        here, used = who_is_here(project, session, character, settings.language)
    except (ProjectDataError, OSError):
        here, used = "", set()
    try:
        rest = memory_selection(
            project, session, max(0, budget - text_tokens(here)), settings.language, [character], exclude=used,
        )
    except (ProjectDataError, OSError):
        rest = MemorySelection()
    text = "\n\n".join(section for section in (here, rest.text) if section)
    return CharacterMemories(text, frozenset(used) | rest.ids, budget)


def character_turn(
    project: Project, session: Session, character: Slug, memories: str, language: Language, *, leaving: bool = False,
    entering: bool = False, verbosity: Verbosity = "balanced",
) -> str:
    """The last part of an NPC's prompt: who it is, its card, what it knows of who is here, its profile and memories,
    how it is now and the request for its turn.

    When leaving, the turn is the NPC's exit from the scene; when entering, its entrance. A length other than balanced is recalled in the request
    itself: as a separate last line, it made local models answer like a transcript line, with their name label.
    """
    name = project.npc_name(session, character)
    sections = [prompt_text("turns.yours", language, name=name), who_you_are(project, session, character, language)]
    if memories:
        sections.append(memories)
    news: list[str] = []
    try:
        campaign_news = scene_news(project, session)
        news = campaign_news.news(character, language)
        location = project.scene_location_names(session)[0]
        focus = scene_focus(project, session, location, name, character)
        if heard := campaign_news.heard_about(character, focus.mentions, language):
            sections.append("\n".join([prompt_text("turns.hearsay", language), *(f"- {line}" for line in heard)]))
    except (ProjectDataError, OSError):
        pass
    # How the character is now comes last, beside the request, where the model follows it best.
    if now := project.now_text(project.card_data(session.cards, character), language, news):
        sections.append(f"{prompt_text('turns.now', language)}\n\n{now}")
    if leaving:
        sections.append(prompt_rules("turn_leaving", language, name=name))
    elif entering:
        sections.append(prompt_rules("turn_entering", language, name=name))
    else:
        sections.append(f"{prompt_text('turns.answer', language)}\n{prompt_text('turns.write', language, name=name)}")
    if verbosity != "balanced":
        sections[-1] += " " + prompt_text(f"length.reminder.character.{verbosity}", language)
    return "\n\n".join(sections)
