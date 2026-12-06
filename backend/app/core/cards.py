"""The structured data of the characters' cards, in a YAML front matter with English keys.

A card is a Markdown file. Its front matter, between two `---` lines at the top, holds what the app reads: where the
character lives, what is said of it area by area, its strengths and weaknesses, its way of speaking, its inner life
(ambition, short-term goals, fears and commitments) and its relationships, with places
named by location id and people by card id. The body after it, from the `#` title, is free text in the world's language.
"""

import re
from dataclasses import dataclass, field
from threading import RLock
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from app.core.models import ProjectDataError, Slug
from app.core.names import name_key
from app.i18n import CATALOGS, translate


FIRST_HEADING = re.compile(r"^#[ \t]+([^\n]+)\n?", re.MULTILINE)
SECTION_HEADING = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)
FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*$\n?", re.DOTALL | re.MULTILINE)
# Guards every write of a card: the World window's saves and the app's own updates of a campaign's cards.
CARD_LOCK = RLock()
# The place of what is said everywhere.
EVERYWHERE = "everywhere"

Text = Annotated[str, StringConstraints(strip_whitespace=True)]
BodyField = Literal["appearance", "personality"]


class Fame(BaseModel):
    """What is said of a character in an area, known to whoever lives there or in a location inside it."""

    # A location id, or «everywhere».
    place: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    text: Text = ""

    @property
    def everywhere(self) -> bool:
        return self.place == EVERYWHERE


class Relation(BaseModel):
    """What the character feels for a person: a character with a card, or a person without one."""

    character: Slug | None = None
    name: Text = ""
    bond: Text = ""
    feeling: Text = ""

    @model_validator(mode="after")
    def check_person(self) -> "Relation":
        if bool(self.character) == bool(self.name):
            raise ValueError("a relation names either a character or a name")
        return self


class CardData(BaseModel):
    # Keys the app does not know are kept as they are.
    model_config = ConfigDict(extra="allow")

    home: Text | None = None
    reputation: list[Fame] = Field(default_factory=list)
    strengths: Text = ""
    weakness: Text = ""
    speech: Text = ""
    # The inner life of an NPC, its own: it reaches its turns, never the narrator of a scene in turns.
    ambition: Text = ""
    goals: list[Text] = Field(default_factory=list)
    fears: Text = ""
    commitments: list[Text] = Field(default_factory=list)
    relations: list[Relation] = Field(default_factory=list)
    # How the character is now, kept only on a campaign's copy and rewritten by the app at the end of each scene,
    # with goals and commitments: lasting mood, passing wounds and tiredness, what others asked and still waits for
    # an answer. What the character learned lately comes from the world's events.
    mood: Text = ""
    condition: Text = ""
    pending: list[Text] = Field(default_factory=list)
    # Where recent memories pull against the character's nature; they fade unless more memories confirm them.
    tensions: list[Text] = Field(default_factory=list)
    # On a location's card: what is said there when a campaign starts.
    rumors: list[Text] = Field(default_factory=list)

    @property
    def inner_life(self) -> bool:
        return bool(self.ambition or self.goals or self.fears or self.commitments)

    @property
    def state(self) -> bool:
        return bool(self.mood or self.condition or self.pending or self.tensions)


@dataclass(frozen=True)
class Card:
    data: CardData = field(default_factory=CardData)
    # The Markdown after the front matter, from the title.
    body: str = ""


class CardDumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        # The items of a list indented under their key, as people write them.
        return super().increase_indent(flow, False)


def represent_text(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    """Several lines as a block; a text that needs quotes in double quotes, so an apostrophe stays as it is."""
    if "\n" in value:
        style = "|"
    elif not value or not dumper.analyze_scalar(value).allow_block_plain:
        style = '"'
    else:
        style = None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


CardDumper.add_representer(str, represent_text)


def without_front_matter(text: str) -> str:
    return text[match.end():] if (match := FRONT_MATTER.match(text)) else text


def parse_card(text: str, label: str) -> Card:
    """A card's text as its data and its body; label names the card in the error of an unreadable front matter."""
    match = FRONT_MATTER.match(text)
    if match is None:
        return Card(body=text.strip())
    try:
        data = CardData.model_validate(yaml.safe_load(match[1]) or {})
    except (yaml.YAMLError, ValidationError) as error:
        raise ProjectDataError("error.card.invalid_front_matter", path=label) from error
    return Card(data=data, body=text[match.end():].strip())


# Keys an NPC card always writes, even empty, so that a card written by hand shows them to fill.
NPC_KEYS = ("strengths", "weakness")


def render_card(card: Card, always: tuple[str, ...] = ()) -> str:
    """The card as Markdown with its front matter; the keys in always are written even when empty."""
    written = card.data.model_dump(exclude_defaults=True)
    data = {
        key: written[key] if key in written else getattr(card.data, key)
        for key in card.data.model_dump() if key in written or key in always
    }
    dumped = yaml.dump(data, Dumper=CardDumper, allow_unicode=True, sort_keys=False, width=1_000_000)
    front = f"---\n{dumped}---\n\n" if data else ""
    return f"{front}{card.body.strip()}\n"


def split_card(body: str) -> tuple[str, str, list[tuple[str, str]]]:
    """The title, the text before the first section and each level-two section with its heading."""
    heading = FIRST_HEADING.search(body)
    title = heading[1].strip() if heading else ""
    rest = body[heading.end():] if heading else body
    intro, *parts = SECTION_HEADING.split(rest)
    sections = [(name.strip(), text.strip()) for name, text in zip(parts[::2], parts[1::2])]
    return title, intro.strip(), sections


def body_field(heading: str) -> BodyField | None:
    """The field a body heading holds, recognized in every interface language: «Aspetto» or «Appearance»."""
    key = name_key(heading)
    for body in ("appearance", "personality"):
        if any(key == name_key(translate(language, f"card.{body}")) for language in CATALOGS):
            return body
    return None
