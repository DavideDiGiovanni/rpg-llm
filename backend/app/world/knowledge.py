"""What the people of a world know of each other before play: the public data of their cards.

The front matter of a card may name where the character lives, `home`, and what is said of it area by area,
`reputation`, each entry in a location or everywhere. Whoever lives inside an area knows what is said in it, and nothing
else of the card.
"""

from dataclasses import dataclass, field

from app.core.cards import Fame
from app.core.models import CardSource
from app.core.storage import MARKDOWN_LINK, Project


@dataclass(frozen=True)
class PublicFace:
    name: str
    home: str | None
    fame: list[Fame] = field(default_factory=list)
    # The characters in the card's relationships.
    relations: frozenset[str] = frozenset()
    slug: str = ""


def public_face(project: Project, cards: CardSource, slug: str) -> PublicFace:
    path = project.card_path(cards, slug)
    name = project.display_name(path) if path.is_file() else slug
    data = project.card_data(cards, slug)
    relations = frozenset(relation.character for relation in data.relations if relation.character)
    return PublicFace(name=name, home=data.home, fame=data.reputation, relations=relations, slug=slug)


def lives_in(knower: PublicFace, area: str | None) -> bool:
    """Whether the knower lives in the area or in a location inside it."""
    if knower.home is None or area is None:
        return False
    return knower.home == area or knower.home.startswith(f"{area}/")


def hears(knower: PublicFace, entry: Fame) -> bool:
    """Whether the knower has heard what is said in that area: what is said everywhere, everyone has."""
    return entry.everywhere or lives_in(knower, entry.place)


def known_text(knower: PublicFace, known: PublicFace) -> str:
    """What the knower has heard of the other character, without links: empty when nothing."""
    if knower is known:
        return ""
    return "\n\n".join(MARKDOWN_LINK.sub(r"\1", entry.text) for entry in known.fame if hears(knower, entry))


def prior_knowledge(project: Project, cards: CardSource, knower: PublicFace, others: list[str]) -> dict[str, str]:
    """What the knower knew of each of the world's characters given by slug, by name, for those it knows."""
    faces = [public_face(project, cards, other) for other in others]
    return {face.name: text for face in faces if (text := known_text(knower, face))}
