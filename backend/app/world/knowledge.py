"""What the people of a world know of each other before play: the public section of their cards.

A card may have a «## Cosa si sa in giro» section: «Vive a:» names where the character lives, the text after it is what
is said there, and each «Noto a:» line names another area, or «ovunque», followed by what is said there. Whoever lives
inside an area knows what is said in it, and nothing else of the card. The player character's reputation works the same.
"""

from dataclasses import dataclass, field

from app.core.models import Session
from app.core.names import name_key
from app.core.storage import FIRST_HEADING, MARKDOWN_LINK, CastKind, FameEntry, Project, read_text
from app.world.people import card_relations


PLAYER_LABEL = "Il personaggio del giocatore"
KNOWLEDGE_RULE = (
    "Ciò che ogni personaggio sapeva degli altri prima di questa scena, oltre ai rapporti della sua scheda. "
    "Il resto della scheda di un PNG è segreto per gli altri finché non lo scoprono in gioco."
)


@dataclass(frozen=True)
class PublicFace:
    name: str
    home: str | None
    fame: list[FameEntry] = field(default_factory=list)
    # The name keys of the people in the card's Rapporti section.
    relations: frozenset[str] = frozenset()


def public_face(project: Project, world: str, kind: CastKind, slug: str) -> PublicFace:
    path = project.card_path(world, kind, slug)
    card = read_text(path) if path.is_file() else ""
    heading = FIRST_HEADING.search(card)
    # The player card's title is library metadata, which may name an otherwise unknown player character.
    name = PLAYER_LABEL if kind == "players" else heading[1].strip() if heading else slug
    relations = frozenset(name_key(name) for relation in card_relations(card) for name in relation.names)
    public = project.public_card(world, kind, slug)
    return PublicFace(name=name, home=public.home, fame=public.fame, relations=relations)


def lives_in(knower: PublicFace, area: str | None) -> bool:
    """Whether the knower lives in the area or in a location inside it."""
    if knower.home is None or area is None:
        return False
    return knower.home == area or knower.home.startswith(f"{area}/")


def hears(knower: PublicFace, entry: FameEntry) -> bool:
    """Whether the knower has heard what is said in that area: what is said everywhere, everyone has."""
    return entry.everywhere or lives_in(knower, entry.place)


def known_text(knower: PublicFace, known: PublicFace) -> str:
    """What the knower has heard of the other character, without links: empty when nothing."""
    if knower is known:
        return ""
    return "\n\n".join(MARKDOWN_LINK.sub(r"\1", entry.text) for entry in known.fame if hears(knower, entry))


def known_reputation(project: Project, world: str, knower: PublicFace, player: str) -> str:
    """What the knower has heard of the player character, for the memory analysis."""
    return known_text(knower, public_face(project, world, "players", player))


def prior_knowledge(project: Project, world: str, knower: PublicFace, others: list[str]) -> dict[str, str]:
    """What the knower knew of each of the world's NPCs given by slug, by name, for those it knows."""
    faces = [public_face(project, world, "characters", other) for other in others]
    return {face.name: text for face in faces if (text := known_text(knower, face))}


def knowledge_section(project: Project, session: Session, present: list[str]) -> str:
    """For the narrator: what each person of the scene knows of the NPCs present who have a public section.

    A pair already tied by the knower's Rapporti section is left out: the narrator has that relationship in the card.
    """
    npcs = [public_face(project, session.world, "characters", character) for character in present]
    player = public_face(project, session.world, "players", session.player)
    lines = []
    for knower in [*npcs, player]:
        for known in npcs:
            if known is knower or not known.fame or name_key(known.name) in knower.relations:
                continue
            if text := known_text(knower, known):
                lines.append(f"- {knower.name} sa di {known.name} soltanto ciò che si dice in giro: «{text}»")
            else:
                lines.append(
                    f"- {knower.name} non conosce la reputazione di {known.name}: ne sa solo ciò che dicono i rapporti "
                    "della sua scheda, se ce ne sono, e ciò che vede o scopre in gioco."
                )
    lines.extend(reputation_lines(project, session, npcs, player))
    return "\n".join(["# Cosa sanno l'uno dell'altro", KNOWLEDGE_RULE, *lines]) if lines else ""


def reputation_lines(project: Project, session: Session, npcs: list[PublicFace], player: PublicFace) -> list[str]:
    """Which areas' reputation of the player character each NPC present has heard."""
    if not player.fame:
        return []
    lines = []
    for npc in npcs:
        places = [
            "ovunque" if entry.everywhere else project.location_name(session.world, entry.place)
            for entry in player.fame if hears(npc, entry)
        ]
        if places:
            lines.append(f"- {npc.name} conosce la reputazione del personaggio del giocatore: {', '.join(places)}.")
        else:
            lines.append(f"- {npc.name} non conosce la reputazione del personaggio del giocatore.")
    return lines
