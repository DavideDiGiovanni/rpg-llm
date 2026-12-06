"""The campaign aliases: the names the characters use for the same person, gathered under that person."""

import re
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from app.core.models import CardSource, ProjectDataError, Slug
from app.core.names import name_key, plain
from app.core.storage import Project, read_text, write_atomically


ALIAS_FILE = "aliases.json"
# Guards every read-modify-write of an alias archive.
ALIAS_LOCK = Lock()
AliasStatus = Literal["pending", "approved", "dismissed"]
# Alias keys that are also everyday words match only after a definite article: «che cosa» names nobody.
EVERYDAY_KEYS = {"cosa": r"(?:la|della|alla|dalla|nella|sulla)\s+cosa"}


class AliasName(BaseModel):
    id: Slug
    name: str
    status: AliasStatus = "pending"
    origin: Literal["model", "manual"]
    reason: str = ""
    # The approved memories the model cited, worded as they were at the time.
    memories: list[str] = Field(default_factory=list)
    created_at: AwareDatetime


class CardLink(BaseModel):
    # Only characters have cards among people; the kind keeps the links and the person ids readable.
    kind: Literal["characters"] = "characters"
    id: Slug


class Person(BaseModel):
    id: Slug
    card: CardLink | None = None
    names: list[AliasName] = Field(default_factory=list)


class AliasArchive(BaseModel):
    people: list[Person] = Field(default_factory=list)
    # Keys of the names already sent to the model, so the end of a scene asks only about new ones.
    examined: list[str] = Field(default_factory=list)
    # Keys of the world-state characters the player keeps as extras, never proposed again as NPCs.
    extras: list[str] = Field(default_factory=list)


class PersonView(BaseModel):
    """A person of the campaign: the card title, if any, and the approved names are its aliases."""

    id: Slug
    name: str
    card: CardLink | None
    aliases: list[str]
    names: list[AliasName]


def card_person_id(card: CardLink) -> str:
    return f"{card.kind}-{card.id}"


def alias_id(person_id: str, name: str) -> str:
    return sha256(f"{person_id}|{name_key(name)}".encode()).hexdigest()


def alias_path(project: Project, world: Slug, campaign: Slug) -> Path:
    return project.campaign_dir(world, campaign) / ALIAS_FILE


def read_aliases(project: Project, world: Slug, campaign: Slug) -> AliasArchive:
    path = alias_path(project, world, campaign)
    try:
        return AliasArchive.model_validate_json(read_text(path))
    except FileNotFoundError:
        return AliasArchive()
    except ValidationError as error:
        raise ProjectDataError("error.aliases.unreadable") from error


def save_aliases(project: Project, world: Slug, campaign: Slug, archive: AliasArchive) -> None:
    data = archive.model_dump_json(indent=2).encode("utf-8") + b"\n"
    write_atomically(project.root, alias_path(project, world, campaign), data)


def unique_names(names: list[str]) -> list[str]:
    keys: dict[str, str] = {}
    for name in names:
        if name_key(name):
            keys.setdefault(name_key(name), name)
    return list(keys.values())


def campaign_people(project: Project, cards: CardSource, archive: AliasArchive) -> list[PersonView]:
    """Every card of the world, then the people without a card."""
    stored = {card_person_id(person.card): person for person in archive.people if person.card}
    people: list[PersonView] = []
    for entry in project.cast(cards):
        card = CardLink(id=entry.id)
        person = stored.pop(card_person_id(card), Person(id=card_person_id(card), card=card))
        approved = [alias.name for alias in person.names if alias.status == "approved"]
        people.append(PersonView(
            id=person.id, name=entry.name, card=card, aliases=unique_names([entry.name, *approved]),
            names=person.names,
        ))
    # People whose card was removed from the world stay with their names.
    for person in [*stored.values(), *(person for person in archive.people if person.card is None)]:
        approved = unique_names([alias.name for alias in person.names if alias.status == "approved"])
        name = approved[0] if approved else (person.names[0].name if person.names else person.id)
        people.append(PersonView(id=person.id, name=name, card=person.card, aliases=approved, names=person.names))
    return people


def add_placeholder(project: Project, world: Slug, campaign: Slug, name: str) -> None:
    """Give a name that belongs to nobody its own person without a card, so it has one handle from now on."""
    with ALIAS_LOCK:
        archive = read_aliases(project, world, campaign)
        if not name_key(name) or name_key(name) in alias_owners(campaign_people(project, CardSource(world, campaign), archive)):
            return
        person_id = uuid4().hex
        archive.people.append(Person(id=person_id, names=[AliasName(
            id=alias_id(person_id, name), name=name, status="approved", origin="model", created_at=datetime.now(UTC),
        )]))
        save_aliases(project, world, campaign, archive)


def keep_former_name(project: Project, cards: CardSource, card: CardLink, name: str) -> None:
    """Keep the former title of a renamed campaign card as an approved alias of its person.

    A name that already belongs to someone, the card included, stays where it is.
    """
    assert cards.campaign is not None
    with ALIAS_LOCK:
        archive = read_aliases(project, cards.world, cards.campaign)
        if not name_key(name) or name_key(name) in alias_owners(campaign_people(project, cards, archive)):
            return
        person = next((person for person in archive.people if person.card == card), None)
        if person is None:
            person = Person(id=card_person_id(card), card=card)
            archive.people.append(person)
        known = next((alias for alias in person.names if name_key(alias.name) == name_key(name)), None)
        if known is not None:
            known.status = "approved"
        else:
            person.names.append(AliasName(
                id=alias_id(person.id, name), name=name, status="approved", origin="manual",
                created_at=datetime.now(UTC),
            ))
        save_aliases(project, cards.world, cards.campaign, archive)


def alias_owners(people: list[PersonView]) -> dict[str, PersonView]:
    return {name_key(alias): person for person in people for alias in person.aliases}


def alias_pattern(keys: list[str]) -> re.Pattern[str] | None:
    """A pattern finding any of the alias keys as whole words in plain text."""
    patterns = {EVERYDAY_KEYS.get(key, re.escape(key).replace(r"\ ", r"\s+")) for key in keys if key}
    alternatives = sorted(patterns, key=len, reverse=True)
    return re.compile(rf"\b(?:{'|'.join(alternatives)})\b") if alternatives else None


def present_aliases(people: list[PersonView], texts: list[str], npc: Slug | None) -> list[str]:
    """The alias keys of the people in the scene: those whose aliases appear in the texts. The scene's NPC is left
    out, because it appears in nearly every memory of its own.
    """
    scene_text = plain(" ".join(texts))
    keys: list[str] = []
    own_card = CardLink(id=npc) if npc else None
    for person in people:
        if own_card is not None and person.card == own_card:
            continue
        person_keys = [name_key(alias) for alias in person.aliases]
        pattern = alias_pattern(person_keys)
        if pattern and pattern.search(scene_text):
            keys += person_keys
    return keys


def card_owners(project: Project, cards: CardSource) -> dict[str, Slug]:
    """The card of each name of the campaign's people, by name key, aliases included."""
    assert cards.campaign is not None
    people = campaign_people(project, cards, read_aliases(project, cards.world, cards.campaign))
    return {key: person.card.id for key, person in alias_owners(people).items() if person.card is not None}


def other_names(project: Project, cards: CardSource, characters: list[Slug]) -> dict[str, list[str]]:
    """The aliases of each character given, by card title, for those with more than one name."""
    assert cards.campaign is not None
    wanted = set(characters)
    people = campaign_people(project, cards, read_aliases(project, cards.world, cards.campaign))
    return {
        person.name: person.aliases[1:] for person in people
        if person.card is not None and person.card.id in wanted and len(person.aliases) > 1
    }
