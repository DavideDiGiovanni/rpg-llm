"""Scenes in turns: the prompts of the narrator's and the NPCs' turns and the pass marker of an NPC."""

import re
from functools import partial

from app.core.models import ProjectDataError, Session, Slug
from app.core.prompts import prompt_rules, prompt_text
from app.core.storage import Project, without_title
from app.i18n import Language
from app.llm.provider import Settings
from app.memories.narrator import memory_context
from app.world.knowledge import known_reputation, public_face


# An NPC with nothing to add opens its reply with a marker, in either prompt language.
PASS_MARKER = re.compile(r"^\s*\[(?:PASSA|PASS)\]\s*", re.IGNORECASE)


def split_pass(text: str) -> tuple[str, bool]:
    """The text of an NPC turn without the pass marker, and whether the NPC passed."""
    stripped = PASS_MARKER.sub("", text, count=1)
    return stripped.strip(), stripped != text


def narrator_turns_section(project: Project, language: Language, names: list[str]) -> str:
    """What the narrator's prompt adds in a scene in turns, naming the NPCs who play their own turns."""
    section = f"{prompt_text('turns.heading', language)}\n{prompt_rules('narrator_turns', language)}"
    if names:
        section += "\n" + prompt_text("turns.cast", language, names=", ".join(names))
    return section


def character_system(project: Project, session: Session, settings: Settings) -> str:
    """The part of an NPC's prompt shared by every NPC of the scene: rules, setting, who is present and the moment.

    It holds nothing of a single NPC, so the transcript that follows it is read again from the model's cache.
    """
    text = partial(prompt_text, language=settings.language)
    present = [project.npc_name(session, character) for character in session.present_characters()]
    presence = "\n".join([
        text("turns.present"),
        text("turns.player", name=project.player_name(session)),
        *(text("turns.npc", name=name) for name in present),
    ])
    sections = [
        prompt_rules("character_turn", settings.language),
        *project.setting_sections(session, settings.language),
        presence,
        *project.player_sections(session, settings.language, reputation=False),
    ]
    return "\n\n".join(sections)


def character_memories(project: Project, session: Session, character: Slug, settings: Settings) -> str:
    """The NPC's profile and memories for its turn, the only ones its prompt receives."""
    try:
        return memory_context(
            project, session, min(1024, settings.game.options.num_ctx // 10), settings.language, [character],
        )
    except (ProjectDataError, OSError):
        return ""


def character_turn(
    project: Project, session: Session, character: Slug, memories: str, language: Language, *, leaving: bool = False,
) -> str:
    """The last part of an NPC's prompt: who it is, its card, what it heard of the player character, its profile and
    memories, and the request for its turn.

    When leaving, the turn is the NPC's exit from the scene.
    """
    name = project.npc_name(session, character)
    sections = [
        prompt_text("turns.yours", language, name=name),
        without_title(project.card(session.world, "characters", character, language)),
    ]
    if heard := known_reputation(project, session.world, public_face(project, session.world, "characters", character),
                                 session.player):
        sections.append(f"{prompt_text('turns.reputation', language)}\n{heard}")
    if memories:
        sections.append(memories)
    if leaving:
        sections.append(prompt_rules("turn_leaving", language, name=name))
    else:
        sections.append(prompt_text("turns.write", language, name=name))
    return "\n\n".join(sections)
