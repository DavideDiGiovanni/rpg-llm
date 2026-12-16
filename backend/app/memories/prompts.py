from typing import Any

from app.core.models import Session, Slug
from app.core.prompts import prompt_rules
from app.core.storage import Project
from app.i18n import Language


def memory_style(language: Language) -> str:
    """The writing rules of memories, shared by recall, unification, rewrites and merges."""
    return prompt_rules("memory_style", language)


def memory_instructions(language: Language) -> str:
    """The recall prompt: the rules of the recollection followed by the writing rules."""
    return f"{prompt_rules('memory', language)}\n\n{memory_style(language)}"


def voice_source(project: Project, session: Session, character: Slug) -> dict[str, str]:
    """The request's your_voice entry, from the speech of the character's card, when it has one."""
    speech = project.card_data(session.cards, character).speech
    return {"your_voice": speech} if speech else {}


def priorities_source(project: Project, session: Session, character: Slug) -> dict[str, Any]:
    """What matters to the character, from its card: ambition, fears, goals in progress and tensions."""
    data = project.card_data(session.cards, character)
    priorities = {"ambition": data.ambition, "fears": data.fears, "goals": data.goals, "tensions": data.tensions}
    return {key: value for key, value in priorities.items() if value}
