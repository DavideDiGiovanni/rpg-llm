"""Linking the names the NPCs use to the people of a campaign: automatic matches, proposals of the Memoria profile
and changes by hand."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, StringConstraints

from app.campaign.cast import campaign_archive
from app.core.models import Campaign, CardSource, Slug
from app.core.prompts import prompt_rules
from app.core.schemas import ProposalReview
from app.core.storage import Project, intro, without_title
from app.core.tasks import CLAIMS
from app.i18n import AppError, Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import MEMORY_FILE, current_profile
from app.training.collection import append_review
from app.world.aliases import (
    ALIAS_LOCK,
    AliasArchive,
    AliasName,
    Person,
    PersonView,
    alias_id,
    alias_owners,
    alias_pattern,
    campaign_people,
    name_key,
    plain,
    read_aliases,
    save_aliases,
)
from app.world.state import facts_in_force, read_campaign_world


MEMORIES_PER_NAME = 6
LINK_MEMORY_LIMIT = 40
AliasText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class LinkProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    names: Annotated[list[AliasText], Field(min_length=1, max_length=6)]
    # The number of a known person, or 0 for a new person without a card.
    person: Annotated[int, Field(strict=True, ge=0)]
    memories: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=1, max_length=10)]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=400)]


class LinkAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    links: Annotated[list[LinkProposal], Field(max_length=8)]


class LinkRequest(BaseModel):
    # False at the end of a scene: only the names never sent to the model.
    all: bool = False


class NewAlias(BaseModel):
    name: AliasText


class MergeRequest(BaseModel):
    into: Slug


class AliasState(BaseModel):
    people: list[PersonView]
    # Names used in the relations and in the world state that belong to no person.
    unlinked: list[str]
    rejected_proposals: NonNegativeInt = 0


class Mention(BaseModel):
    """Where a name to link is used: an NPC's relation or the world state."""

    who: str
    text: str
    # The ids of the approved memories a relation cites.
    memories: list[str] = Field(default_factory=list)


class CampaignNames(BaseModel):
    """The names used in a campaign, with where they appear, and the approved memories of its NPCs."""

    mentions: dict[str, list[Mention]] = Field(default_factory=dict)
    spelling: dict[str, str] = Field(default_factory=dict)
    # NPC name and text of every approved memory, by memory id.
    memories: dict[str, tuple[str, str]] = Field(default_factory=dict)


LINK_SCHEMA = LinkAnalysis.model_json_schema()


def campaign_names(project: Project, campaign: Campaign) -> CampaignNames:
    names = CampaignNames()

    def mention(name: str, found: Mention) -> None:
        key = name_key(name)
        if key:
            names.spelling.setdefault(key, name)
            names.mentions.setdefault(key, []).append(found)

    npc_folder = project.campaign_dir(campaign.world, campaign.id) / "characters"
    for path in sorted(npc_folder.glob(f"*/{MEMORY_FILE}")):
        slug = path.parent.name
        card = project.card_path(campaign.cards, "characters", slug)
        npc = project.display_name(card) if card.is_file() else slug
        archive = campaign_archive(project, campaign.world, campaign.id, slug)
        texts = {entry.id: entry.text for entry in archive.entries if entry.status == "approved"}
        names.memories.update({memory_id: (npc, text) for memory_id, text in texts.items()})
        for version in current_profile(archive):
            if version.person:
                cited = [memory_id for memory_id in version.memories if memory_id in texts]
                mention(version.person, Mention(who=npc, text=version.text, memories=cited))
    for fact in facts_in_force(read_campaign_world(project, campaign.world, campaign.id)):
        if fact.kind == "character":
            mention(fact.subject, Mention(who="world_state", text=fact.text))
    return names


def unlinked_names(names: CampaignNames, people: list[PersonView], archive: AliasArchive, only_new: bool) -> list[str]:
    """The keys of the names that belong to no person and wait for no review, in order of appearance."""
    owned = alias_owners(people)
    proposed = {name_key(alias.name) for person in archive.people for alias in person.names if alias.status == "pending"}
    skipped = owned.keys() | proposed | (set(archive.examined) if only_new else set())
    return [key for key in names.mentions if key not in skipped]


def link_messages(
    people: list[PersonView], names: CampaignNames, keys: list[str], project: Project, cards: CardSource, language: Language,
) -> tuple[list[ChatMessage], list[str]]:
    """Build the request and return the texts of the memories in the order the model sees them, numbered from 1."""
    memory_ids: list[str] = []
    for key in keys:
        pattern = alias_pattern([key])
        cited = [memory_id for found in names.mentions[key] for memory_id in found.memories]
        cited += [memory_id for memory_id, (_npc, text) in names.memories.items() if pattern.search(plain(text))]
        for memory_id in list(dict.fromkeys(cited))[:MEMORIES_PER_NAME]:
            if memory_id not in memory_ids:
                memory_ids.append(memory_id)
    memory_ids = memory_ids[:LINK_MEMORY_LIMIT]

    def presentation(person: PersonView) -> str:
        if person.card is None:
            return ""
        return intro(without_title(project.card_body(cards, person.card.kind, person.card.id)))

    sources = {
        "people": [
            {
                "number": number, "name": person.name, "aliases": person.aliases,
                "card": {"players": "player_character", "characters": "npc"}.get(
                    person.card.kind if person.card else "", "none"),
                "introduction": presentation(person),
            }
            for number, person in enumerate(people, start=1)
        ],
        "names_to_link": [
            {
                "name": names.spelling[key],
                "appears_in": [{"who": found.who, "text": found.text} for found in names.mentions[key]],
            }
            for key in keys
        ],
        "memories": [
            {"number": number, "npc": names.memories[memory_id][0], "text": names.memories[memory_id][1]}
            for number, memory_id in enumerate(memory_ids, start=1)
        ],
    }
    messages: list[ChatMessage] = json_request(prompt_rules("alias_links", language), sources)
    return messages, [names.memories[memory_id][1] for memory_id in memory_ids]


def stored_person(archive: AliasArchive, person: PersonView) -> Person:
    """The stored record of a person, created for a card that has no names of its own yet."""
    found = next((stored for stored in archive.people if stored.id == person.id), None)
    if found is None:
        found = Person(id=person.id, card=person.card)
        archive.people.append(found)
    return found


def apply_links(
    analysis: LinkAnalysis, people: list[PersonView], names: CampaignNames, keys: list[str],
    memory_texts: list[str], archive: AliasArchive,
) -> list[dict[str, Any]]:
    """Add the valid proposals to the archive as pending names and describe the outcome of each."""
    waiting = set(keys)
    now = datetime.now(UTC)
    outcomes: list[dict[str, Any]] = []
    for proposal in analysis.links:
        proposed = list(dict.fromkeys(key for key in map(name_key, proposal.names) if key in waiting))
        cited = [memory_texts[number - 1] for number in dict.fromkeys(proposal.memories) if number <= len(memory_texts)]
        if not proposed:
            reason = "None of the names is waiting to be linked."
        elif proposal.person > len(people):
            reason = "The person does not exist."
        elif proposal.person == 0 and len(proposed) < 2:
            reason = "A new person gathers at least two names."
        elif not cited:
            reason = "The proposal cites no approved memory."
        else:
            if proposal.person:
                person = stored_person(archive, people[proposal.person - 1])
            else:
                person = Person(id=uuid4().hex)
                archive.people.append(person)
            name_ids = []
            for key in proposed:
                # A name dismissed earlier for the same person makes way for the new proposal.
                name_id = alias_id(person.id, names.spelling[key])
                name_ids.append(name_id)
                person.names = [alias for alias in person.names if alias.id != name_id]
                person.names.append(AliasName(
                    id=name_id, name=names.spelling[key], origin="model", reason=proposal.reason, memories=cited,
                    created_at=now,
                ))
            waiting -= set(proposed)
            outcomes.append({"names": proposed, "ids": name_ids, "outcome": "accepted"})
            continue
        outcomes.append({"names": proposal.names, "outcome": "rejected", "reason": reason})
    return outcomes


def find_name(archive: AliasArchive, name_id: str) -> tuple[Person, AliasName]:
    for person in archive.people:
        for alias in person.names:
            if alias.id == name_id:
                return person, alias
    raise AppError("error.aliases.not_found", status_code=404)


def check_free(people: list[PersonView], name: str) -> None:
    owner = alias_owners(people).get(name_key(name))
    if owner is not None:
        raise AppError("error.aliases.taken", status_code=409, name=name, owner=owner.name)


def aliases_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/campaigns/{campaign_id}/aliases")

    def state(campaign: Campaign, archive: AliasArchive, rejected: int = 0) -> AliasState:
        people = campaign_people(project, campaign.cards, archive)
        names = campaign_names(project, campaign)
        return AliasState(
            people=people,
            unlinked=[names.spelling[key] for key in unlinked_names(names, people, archive, only_new=False)],
            rejected_proposals=rejected,
        )

    def person_of(campaign: Campaign, archive: AliasArchive, person_id: str) -> PersonView:
        person = next((person for person in campaign_people(project, campaign.cards, archive) if person.id == person_id), None)
        if person is None:
            raise AppError("error.aliases.person_not_found", status_code=404)
        return person

    @router.get("")
    def get_aliases(campaign_id: Slug) -> AliasState:
        campaign = project.campaign(campaign_id)
        return state(campaign, read_aliases(project, campaign.world, campaign.id))

    @router.post("/link")
    def link(campaign_id: Slug, request: LinkRequest) -> AliasState:
        campaign = project.campaign(campaign_id)
        with CLAIMS.claim(("aliases", campaign.id), campaign.id, "error.aliases.link_running"):
            with ALIAS_LOCK:
                archive = read_aliases(project, campaign.world, campaign.id)
                people = campaign_people(project, campaign.cards, archive)
                names = campaign_names(project, campaign)
                keys = unlinked_names(names, people, archive, only_new=not request.all)
            if not keys:
                return state(campaign, archive)
            settings = read_settings()
            profile = settings.memory
            messages, memory_texts = link_messages(people, names, keys, project, campaign.cards, settings.language)
            analysis, record = ask_structured(
                project, provider_factory, profile, messages, LINK_SCHEMA, LinkAnalysis,
                {"task": "aliases", "campaign": campaign_id}, collecting=settings.memory_data_collection,
            )
            with ALIAS_LOCK:
                latest = read_aliases(project, campaign.world, campaign.id)
                people = campaign_people(project, campaign.cards, latest)
                still_unlinked = set(unlinked_names(names, people, latest, only_new=False))
                outcomes = apply_links(
                    analysis, people, names, [key for key in keys if key in still_unlinked], memory_texts, latest,
                )
                latest.examined = list(dict.fromkeys([*latest.examined, *keys]))
                record_analysis(project, {**record, "proposals": outcomes}, collecting=settings.memory_data_collection)
                save_aliases(project, campaign.world, campaign.id, latest)
                rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
                return state(campaign, latest, rejected)

    @router.put("/names/{name_id}")
    def review_name(campaign_id: Slug, name_id: Slug, review: ProposalReview) -> AliasState:
        campaign = project.campaign(campaign_id)
        with ALIAS_LOCK:
            archive = read_aliases(project, campaign.world, campaign.id)
            _person, alias = find_name(archive, name_id)
            if alias.status == "dismissed" and review.status != "dismissed":
                raise AppError("error.proposal.dismissed", status_code=409)
            if review.status == "approved" and alias.status != "approved":
                check_free(campaign_people(project, campaign.cards, archive), alias.name)
            changed = alias.status != review.status
            alias.status = review.status
            save_aliases(project, campaign.world, campaign.id, archive)
            if changed and alias.origin == "model" and read_settings().memory_data_collection:
                append_review(
                    project, session=campaign.id, character=None, entry_id=alias.id, by="tester",
                    decision=review.status, task="aliases", text=alias.name, person=_person.id,
                )
            return state(campaign, archive)

    @router.post("/people/{person_id}/names")
    def add_name(campaign_id: Slug, person_id: Slug, request: NewAlias) -> AliasState:
        campaign = project.campaign(campaign_id)
        with ALIAS_LOCK:
            archive = read_aliases(project, campaign.world, campaign.id)
            people = campaign_people(project, campaign.cards, archive)
            person = stored_person(archive, person_of(campaign, archive, person_id))
            check_free(people, request.name)
            for other in archive.people:
                for alias in other.names:
                    if alias.status == "pending" and name_key(alias.name) == name_key(request.name):
                        alias.status = "dismissed"
            person.names = [alias for alias in person.names if alias.id != alias_id(person.id, request.name)]
            person.names.append(AliasName(
                id=alias_id(person.id, request.name), name=request.name, status="approved", origin="manual",
                created_at=datetime.now(UTC),
            ))
            save_aliases(project, campaign.world, campaign.id, archive)
            return state(campaign, archive)

    @router.delete("/people/{person_id}/names/{name_id}")
    def remove_name(campaign_id: Slug, person_id: Slug, name_id: Slug) -> AliasState:
        campaign = project.campaign(campaign_id)
        with ALIAS_LOCK:
            archive = read_aliases(project, campaign.world, campaign.id)
            person, alias = find_name(archive, name_id)
            if person.id != person_id:
                raise AppError("error.aliases.not_found", status_code=404)
            alias.status = "dismissed"
            save_aliases(project, campaign.world, campaign.id, archive)
            return state(campaign, archive)

    @router.post("/people/{person_id}/merge")
    def merge(campaign_id: Slug, person_id: Slug, request: MergeRequest) -> AliasState:
        campaign = project.campaign(campaign_id)
        with ALIAS_LOCK:
            archive = read_aliases(project, campaign.world, campaign.id)
            source, target = person_of(campaign, archive, person_id), person_of(campaign, archive, request.into)
            if source.id == target.id:
                raise AppError("error.aliases.same_person", status_code=422)
            if source.card and target.card:
                raise AppError("error.aliases.two_cards", status_code=422)
            if source.card:
                source, target = target, source
            moved = stored_person(archive, source)
            kept = stored_person(archive, target)
            kept_ids = {alias.id for alias in kept.names}
            for alias in moved.names:
                if alias_id(kept.id, alias.name) not in kept_ids:
                    kept.names.append(alias.model_copy(update={"id": alias_id(kept.id, alias.name)}))
            archive.people.remove(moved)
            save_aliases(project, campaign.world, campaign.id, archive)
            return state(campaign, archive)

    return router
