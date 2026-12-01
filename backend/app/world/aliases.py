"""The campaign aliases: the names the characters use for the same person, gathered under that person."""

import re
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import Lock
from typing import Literal
from unicodedata import combining, normalize
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from app.core.models import ProjectDataError, Slug
from app.core.storage import CastKind, Project, read_text, write_atomically


ALIAS_FILE = "alias.json"
# Guards every read-modify-write of an alias archive.
ALIAS_LOCK = Lock()
LEADING_ARTICLE = re.compile(r"^(?:(?:il|lo|la|i|gli|le|un|uno|una)\s+|(?:l|un)')")
AliasStatus = Literal["pending", "approved", "dismissed"]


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
    kind: CastKind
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


def plain(text: str) -> str:
    """Text without accents and case, with one kind of apostrophe."""
    stripped = "".join(char for char in normalize("NFD", text) if not combining(char))
    return stripped.casefold().replace("’", "'")


def name_key(name: str) -> str:
    """What two names must share to be the same alias: «il Viandante» and «viandante» share «viandante»."""
    words = " ".join(re.findall(r"[\w']+", plain(name)))
    return LEADING_ARTICLE.sub("", words, count=1).strip()


def card_person_id(card: CardLink) -> str:
    return f"{card.kind}-{card.id}"


def alias_id(person_id: str, name: str) -> str:
    return sha256(f"{person_id}|{name_key(name)}".encode("utf-8")).hexdigest()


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


def player_alias_keys(archive: AliasArchive, player: Slug, official_name: str) -> set[str]:
    card = CardLink(kind="players", id=player)
    return {name_key(official_name)} | {
        name_key(alias.name)
        for person in archive.people if person.card == card
        for alias in person.names if alias.status == "approved"
    }


def campaign_people(project: Project, world: Slug, archive: AliasArchive) -> list[PersonView]:
    """Every card of the world, player characters first, then the people without a card."""
    stored = {card_person_id(person.card): person for person in archive.people if person.card}
    people: list[PersonView] = []
    for kind in ("players", "characters"):
        for entry in project.cast(world, kind):
            card = CardLink(kind=kind, id=entry.id)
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
        if not name_key(name) or name_key(name) in alias_owners(campaign_people(project, world, archive)):
            return
        person_id = uuid4().hex
        archive.people.append(Person(id=person_id, names=[AliasName(
            id=alias_id(person_id, name), name=name, status="approved", origin="model", created_at=datetime.now(UTC),
        )]))
        save_aliases(project, world, campaign, archive)


def alias_owners(people: list[PersonView]) -> dict[str, PersonView]:
    return {name_key(alias): person for person in people for alias in person.aliases}


def alias_pattern(keys: list[str]) -> re.Pattern[str] | None:
    """A pattern finding any of the alias keys as whole words in plain text."""
    alternatives = sorted({re.escape(key).replace(r"\ ", r"\s+") for key in keys if key}, key=len, reverse=True)
    return re.compile(rf"\b(?:{'|'.join(alternatives)})\b") if alternatives else None


def present_aliases(people: list[PersonView], texts: list[str], player: Slug, npc: Slug | None) -> list[str]:
    """The alias keys of the people in the scene.

    The player character is always present, because the narrator addresses them in the second person;
    the others are present when one of their aliases appears in the texts. The scene's NPC is left out,
    because it appears in nearly every memory of its own.
    """
    scene_text = plain(" ".join(texts))
    keys: list[str] = []
    own_card = CardLink(kind="characters", id=npc) if npc else None
    for person in people:
        if own_card is not None and person.card == own_card:
            continue
        person_keys = [name_key(alias) for alias in person.aliases]
        pattern = alias_pattern(person_keys)
        if person.card == CardLink(kind="players", id=player) or (pattern and pattern.search(scene_text)):
            keys += person_keys
    return keys
