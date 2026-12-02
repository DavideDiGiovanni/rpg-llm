import re
from dataclasses import dataclass

from app.core.models import Session, Slug
from app.core.storage import Project
from app.world.aliases import PersonView, alias_pattern, campaign_people, name_key, plain, present_aliases, read_aliases


RELEVANCE_MESSAGES = 8


def scene_names(session: Session, location: str, npc: str) -> set[str]:
    """Proper names in the scene: capitalized words inside a sentence of the last messages, and the location name.

    Sentence-initial words are left out because any word is capitalized there; the NPC's own name is
    left out because it appears in nearly every memory of the NPC.
    """
    names = {word for word in re.findall(r"\w+", location) if word[0].isupper()}
    for message in session.messages[-RELEVANCE_MESSAGES:]:
        if not message.in_story:
            continue
        for clause in re.split(r"[.!?…:;«»\"“”—\n]+", message.content):
            names.update(word for word in re.findall(r"\w+", clause)[1:] if word[0].isupper())
    return names - set(re.findall(r"\w+", npc))


@dataclass(frozen=True)
class SceneFocus:
    """Who and what the scene is about: proper names of the last messages and aliases of the people present."""

    names: set[str]
    aliases: re.Pattern[str] | None

    def mentions(self, text: str) -> bool:
        return bool(self.names & set(re.findall(r"\w+", text)) or (self.aliases and self.aliases.search(plain(text))))


def scene_focus(
    project: Project, session: Session, location: str, npc: str = "", character: Slug | None = None,
    *, people: list[PersonView] | None = None,
) -> SceneFocus:
    if people is None:
        people = campaign_people(project, session.cards, read_aliases(project, session.world, session.campaign))
    recent = [location, *(message.content for message in session.messages[-RELEVANCE_MESSAGES:] if message.in_story)]
    keys = present_aliases(people, recent, session.player, character)
    other_cast = set(session.characters) - {character}
    for person in people:
        if person.card and person.card.kind == "characters" and person.card.id in other_cast:
            keys.extend(name_key(alias) for alias in person.aliases)
    return SceneFocus(scene_names(session, location, npc), alias_pattern(keys))
