"""What the people of a world know of each other before play: the public section of their cards.

A card may have a «## Cosa si sa in giro» section with the lines «Vive a:» and «Noto a:», each naming a location
of the world by link, id or name, followed by what people say about the character. Whoever lives inside the area
where a character is known, by default where that character lives, knows that text and nothing else of the card.
"""

import re
from dataclasses import dataclass
from pathlib import Path

from app.core.models import Session
from app.core.storage import FIRST_HEADING, MARKDOWN_LINK, CastKind, Project, read_text
from app.world.aliases import name_key
from app.world.people import card_relations


PUBLIC_SECTION = re.compile(r"^##[ \t]+Cosa si sa in giro[ \t]*\n(.*?)(?=^#{1,2}[ \t]|\Z)", re.MULTILINE | re.DOTALL)
PLACE_LINE = re.compile(r"^(Vive a|Noto a):[ \t]*(.*?)[ \t]*$", re.MULTILINE)
LINK_TARGET = re.compile(r"^\[[^\]\n]+\]\(([^)\n]*)\)$")
PLAYER_LABEL = "Il personaggio del giocatore"
KNOWLEDGE_RULE = (
    "Ciò che ogni personaggio sapeva degli altri prima di questa scena, oltre ai rapporti della sua scheda. "
    "Il resto della scheda di un PNG è segreto per gli altri finché non lo scoprono in gioco."
)


@dataclass(frozen=True)
class PublicFace:
    name: str
    home: str | None
    known_in: str | None
    text: str
    # The name keys of the people in the card's Rapporti section.
    relations: frozenset[str] = frozenset()


def location_id(project: Project, world: str, card: Path, value: str) -> str | None:
    """The location a «Vive a» or «Noto a» value names: a link to its folder or card, its id or its name."""
    folders = project.location_folders(world)
    if link := LINK_TARGET.match(value):
        target = (card.parent / link[1]).resolve()
        if target.suffix == ".md":
            target = target.parent
        directory = project.location_dir(world).resolve()
        if target.is_relative_to(directory):
            value = target.relative_to(directory).as_posix()
    return next(
        (folder.id for folder in folders if value == folder.id or name_key(value) == name_key(folder.name)), None,
    )


def public_face(project: Project, world: str, kind: CastKind, slug: str) -> PublicFace:
    path = project.card_path(world, kind, slug)
    card = read_text(path) if path.is_file() else ""
    heading = FIRST_HEADING.search(card)
    # The player card's title is library metadata, which may name an otherwise unknown player character.
    name = PLAYER_LABEL if kind == "players" else heading[1].strip() if heading else slug
    relations = frozenset(name_key(name) for relation in card_relations(card) for name in relation.names)
    section = PUBLIC_SECTION.search(card)
    if section is None:
        return PublicFace(name=name, home=None, known_in=None, text="", relations=relations)
    places = {label: location_id(project, world, path, value) for label, value in PLACE_LINE.findall(section[1])}
    text = MARKDOWN_LINK.sub(r"\1", PLACE_LINE.sub("", section[1])).strip()
    return PublicFace(
        name=name, home=places.get("Vive a"), known_in=places.get("Noto a"), text=text, relations=relations,
    )


def knows(knower: PublicFace, known: PublicFace) -> bool:
    """Whether the knower lives inside the area where the other character is known."""
    area = known.known_in or known.home
    if knower is known or knower.home is None or area is None or not known.text:
        return False
    return knower.home == area or knower.home.startswith(f"{area}/")


def prior_knowledge(project: Project, world: str, knower: PublicFace, others: list[str]) -> dict[str, str]:
    """What the knower knew of each of the world's NPCs given by slug, by name, for those it knows."""
    faces = [public_face(project, world, "characters", other) for other in others]
    return {face.name: face.text for face in faces if knows(knower, face)}


def knowledge_section(project: Project, session: Session, present: list[str]) -> str:
    """For the narrator: what each person of the scene knows of the NPCs present who have a public section.

    A pair already tied by the knower's Rapporti section is left out: the narrator has that relationship in the card.
    """
    npcs = [public_face(project, session.world, "characters", character) for character in present]
    player = public_face(project, session.world, "players", session.player)
    lines = []
    for knower in [*npcs, player]:
        for known in npcs:
            if known is knower or not known.text or name_key(known.name) in knower.relations:
                continue
            if knows(knower, known):
                lines.append(f"- {knower.name} sa di {known.name} soltanto ciò che si dice in giro: «{known.text}»")
            else:
                lines.append(
                    f"- {knower.name} non conosce la reputazione di {known.name}: ne sa solo ciò che dicono i rapporti "
                    "della sua scheda, se ce ne sono, e ciò che vede o scopre in gioco."
                )
    return "\n".join(["# Cosa sanno l'uno dell'altro", KNOWLEDGE_RULE, *lines]) if lines else ""
