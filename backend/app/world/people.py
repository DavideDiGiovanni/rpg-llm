"""The people of a campaign as the Personaggi window shows them: who has entered the story and their relations."""

import posixpath
import re
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.campaign.cast import campaign_archive
from app.campaign.portraits import Owner, gallery_folder, read_gallery, thumbnail_url
from app.core.models import SLUG_PATTERN, Campaign, Slug
from app.core.storage import CARD_FILE, CAST, MARKDOWN_LINK, Project
from app.memories.archive import MEMORY_FILE, current_profile
from app.world.alias_links import campaign_names
from app.world.aliases import (
    AliasName,
    CardLink,
    PersonView,
    alias_owners,
    alias_pattern,
    campaign_people,
    name_key,
    plain,
    read_aliases,
)
from app.world.state import facts_in_force, read_campaign_world


RELATIONS_HEADING = re.compile(r"^##\s+Rapporti\s*$", re.MULTILINE)
NEXT_HEADING = re.compile(r"^#{1,2}\s", re.MULTILINE)
PersonStatus = Literal["met", "named", "hidden"]


class Relation(BaseModel):
    """What one person thinks of another, from the base card or from the campaign profile."""

    source: str
    target: str
    label: str = ""
    text: str
    origin: Literal["card", "campaign"]
    memories: list[str] = Field(default_factory=list)


class CampaignPerson(BaseModel):
    id: str
    name: str
    card: CardLink | None
    status: PersonStatus
    # Names used in the relations that belong to no person yet; such a person has no stored record.
    unlinked: bool = False
    aliases: list[str]
    names: list[AliasName]
    thumbnail: str | None = None
    situation: str = ""
    # Lines of the card's Rapporti section that name no known person, as «Sua madre, sarta della casa reale».
    other_relations: list[str] = Field(default_factory=list)


class CampaignPeople(BaseModel):
    player: str | None
    people: list[CampaignPerson]
    relations: list[Relation]


class CardRelation(BaseModel):
    names: list[str]
    # The card each name links to, or None for a name without a link.
    cards: list[CardLink | None]
    label: str
    text: str
    line: str


def card_relations(card: str) -> list[CardRelation]:
    """The lines of the Rapporti section of a card, read as «- Name[ e Name], label: text»."""
    heading = RELATIONS_HEADING.search(card)
    if heading is None:
        return []
    following = NEXT_HEADING.search(card, heading.end())
    section = card[heading.end():following.start() if following else len(card)]
    relations = []
    for line in section.splitlines():
        if not line.strip().startswith("- "):
            continue
        line = line.strip()[2:].strip()
        head, _colon, text = line.partition(":")
        who, _comma, label = head.partition(",")
        names = [name.strip() for name in re.split(r"\s+e\s+", who) if name.strip()]
        relations.append(CardRelation(
            names=[MARKDOWN_LINK.sub(r"\1", name) for name in names], cards=[linked_card(name) for name in names],
            label=label.strip(), text=text.strip(), line=MARKDOWN_LINK.sub(r"\1", line),
        ))
    return relations


def linked_card(name: str) -> CardLink | None:
    """The card a relation name links to, as in «[Ruggero](../ruggero/card.md)»."""
    link = re.fullmatch(r"\[[^\]]+\]\(([^)]+)\)", name)
    if link is None:
        return None
    # Relations are in NPC cards, so the link is relative to a folder in characters/.
    parts = posixpath.normpath(posixpath.join("characters", "card", link[1])).split("/")
    if len(parts) != 3 or parts[0] not in CAST or parts[2] != CARD_FILE or not re.fullmatch(SLUG_PATTERN, parts[1]):
        return None
    return CardLink(kind=parts[0], id=parts[1])


def people_view(project: Project, campaign: Campaign) -> CampaignPeople:
    archive = read_aliases(project, campaign.world, campaign.id)
    people = campaign_people(project, campaign.world, archive)
    owners = alias_owners(people)
    scenes = [project.read(summary.id) for summary in project.summaries() if summary.campaign == campaign.id]
    met_cards = {("players", campaign.player)}
    for scene in scenes:
        met_cards.add(("players", scene.player))
        met_cards.update(("characters", character) for character in scene.characters)
    card_owners = {(person.card.kind, person.card.id): person for person in people if person.card}

    relations: dict[tuple[str, str], Relation] = {}
    other_relations: dict[str, list[str]] = {}
    for person in people:
        if person.card is None or person.card.kind != "characters":
            continue
        card_path = project.card_path(campaign.world, "characters", person.card.id)
        if not card_path.is_file():
            continue
        for found in card_relations(card_path.read_text(encoding="utf-8")):
            targets = [
                card_owners.get((card.kind, card.id)) if card else owners.get(name_key(name))
                for name, card in zip(found.names, found.cards)
            ]
            if not found.text or any(target is None for target in targets):
                other_relations.setdefault(person.id, []).append(found.line)
                continue
            for target in targets:
                relations[person.id, target.id] = Relation(
                    source=person.id, target=target.id, label=found.label, text=found.text, origin="card",
                )

    names = campaign_names(project, campaign)
    unlinked: dict[str, CampaignPerson] = {}
    npc_folder = project.campaign_dir(campaign.world, campaign.id) / "characters"
    for path in sorted(npc_folder.glob(f"*/{MEMORY_FILE}")):
        source = card_owners.get(("characters", path.parent.name))
        if source is None:
            continue
        memory_archive = campaign_archive(project, campaign.world, campaign.id, path.parent.name)
        texts = {entry.id: entry.text for entry in memory_archive.entries if entry.status == "approved"}
        for version in current_profile(memory_archive):
            if not version.person:
                continue
            target = owners.get(name_key(version.person))
            if target is None:
                key = name_key(version.person)
                target = unlinked.setdefault(key, CampaignPerson(
                    id=f"nome-{len(unlinked) + 1}", name=version.person, card=None, status="named",
                    unlinked=True, aliases=[version.person], names=[],
                ))
            card_relation = relations.get((source.id, target.id))
            relations[source.id, target.id] = Relation(
                source=source.id, target=target.id, label=card_relation.label if card_relation else "",
                text=version.text, origin="campaign",
                memories=[texts[memory_id] for memory_id in version.memories if memory_id in texts],
            )

    corpus = plain("\n".join([
        *(message.content for scene in scenes for message in scene.messages if message.in_story),
        *(text for _npc, text in names.memories.values()),
        *(found.text for mentions in names.mentions.values() for found in mentions),
        *(names.spelling.values()),
    ]))
    situations = world_situations(project, campaign, owners)
    result: list[CampaignPerson] = []
    for person in people:
        if person.card and (person.card.kind, person.card.id) in met_cards:
            status: PersonStatus = "met"
        else:
            pattern = alias_pattern([name_key(alias) for alias in person.aliases])
            status = "named" if pattern and pattern.search(corpus) else "hidden"
        result.append(CampaignPerson(
            id=person.id, name=person.name, card=person.card, status=status, aliases=person.aliases,
            names=person.names, thumbnail=portrait(project, campaign.world, person.card),
            situation=situations.get(person.id, ""), other_relations=other_relations.get(person.id, []),
        ))
    result += unlinked.values()
    return CampaignPeople(
        player=next((person.id for person in people if person.card == CardLink(kind="players", id=campaign.player)), None),
        people=result, relations=list(relations.values()),
    )


def world_situations(project: Project, campaign: Campaign, owners: dict[str, PersonView]) -> dict[str, str]:
    """Where each person is and in what condition, from the Personaggi section of the world state."""
    world = read_campaign_world(project, campaign.world, campaign.id)
    situations: dict[str, str] = {}
    for fact in facts_in_force(world):
        owner = owners.get(name_key(fact.subject))
        if fact.kind == "personaggio" and owner is not None:
            situations[owner.id] = fact.text
    return situations


def portrait(project: Project, world: Slug, card: CardLink | None) -> str | None:
    if card is None or not project.card_path(world, card.kind, card.id).is_file():
        return None
    owner = Owner(world, card.kind, card.id)
    gallery = read_gallery(gallery_folder(project, owner), owner)
    return thumbnail_url(owner, gallery.primary) if gallery.primary else None


def people_router(project: Project) -> APIRouter:
    router = APIRouter()

    @router.get("/api/campaigns/{campaign_id}/people")
    def get_people(campaign_id: Slug) -> CampaignPeople:
        return people_view(project, project.campaign(campaign_id))

    return router
