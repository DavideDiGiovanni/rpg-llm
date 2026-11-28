"""Linking the names the NPCs use to the people of a campaign: automatic matches, proposals of the Memoria profile
and changes by hand."""

import json
from datetime import UTC, datetime
from typing import Annotated, Any, Callable
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, StringConstraints, ValidationError

from app.aliases import (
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
from app.cast import campaign_archive, intro, without_title
from app.memories import UNREADABLE_ANALYSIS, MemoryReview, append_memory_log, current_profile
from app.provider import ChatMessage, ChatProvider, GameProfile, ProviderError, Settings, generate_structured_chat
from app.storage import CAST, Campaign, Project, ProjectDataError, Slug
from app.world import WorldArchive, facts_in_force

MEMORIES_PER_NAME = 6
LINK_MEMORY_LIMIT = 40
AliasText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class LinkProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nomi: Annotated[list[AliasText], Field(min_length=1, max_length=6)]
    # The number of a known person, or 0 for a new person without a card.
    persona: Annotated[int, Field(strict=True, ge=0)]
    ricordi: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=1, max_length=4)]
    motivo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=240)]


class LinkAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    collegamenti: Annotated[list[LinkProposal], Field(max_length=8)]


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
LINK_INSTRUCTIONS = """Collega i nomi con cui i PNG di una campagna di gioco di ruolo indicano le persone.
Ricevi le persone note, numerate, con i loro alias e la presentazione della scheda; i nomi da collegare,
con i rapporti e lo stato del mondo in cui compaiono; i ricordi approvati dei PNG, numerati.
Per ogni gruppo di nomi che indicano la stessa persona proponi un collegamento:
- persona: il numero della persona nota a cui appartengono i nomi, oppure 0 per una persona nuova senza
  scheda. Una persona nuova raccoglie almeno due nomi da collegare.
- nomi: i nomi da collegare, scritti come in nomi_da_collegare.
- ricordi: i numeri dei ricordi che provano il collegamento.
- motivo: in una frase, perché i nomi indicano quella persona.
Il personaggio del giocatore è spesso indicato con una descrizione, come «il viandante», oppure con il nome
che ha dichiarato. Collega un nome soltanto quando i ricordi o i rapporti lo provano; nel dubbio lascialo
fuori. Ogni nome compare al massimo in un collegamento. Scrivi in italiano.
Se non trovi collegamenti, restituisci {"collegamenti":[]}."""


def campaign_names(project: Project, campaign: Campaign) -> CampaignNames:
    names = CampaignNames()

    def mention(name: str, found: Mention) -> None:
        key = name_key(name)
        if key:
            names.spelling.setdefault(key, name)
            names.mentions.setdefault(key, []).append(found)

    npc_folder = project.campaign_dir(campaign.world, campaign.id) / CAST["characters"][0]
    for path in sorted(npc_folder.glob("*/memorie.json")):
        slug = path.parent.name
        card = project.card_path(campaign.world, "characters", slug)
        npc = project.display_name(card) if card.is_file() else slug
        archive = campaign_archive(project, campaign.world, campaign.id, slug)
        texts = {entry.id: entry.text for entry in archive.entries if entry.status == "approved"}
        names.memories.update({memory_id: (npc, text) for memory_id, text in texts.items()})
        for version in current_profile(archive):
            if version.person:
                cited = [memory_id for memory_id in version.memories if memory_id in texts]
                mention(version.person, Mention(who=npc, text=version.text, memories=cited))
    world_path = project.campaign_dir(campaign.world, campaign.id) / "stato.json"
    if world_path.is_file():
        try:
            world = WorldArchive.model_validate_json(world_path.read_text(encoding="utf-8"))
        except (ValidationError, UnicodeError) as error:
            raise ProjectDataError("Lo stato del mondo della campagna è illeggibile.") from error
        for fact in facts_in_force(world):
            if fact.kind == "personaggio":
                mention(fact.subject, Mention(who="stato del mondo", text=fact.text))
    return names


def unlinked_names(names: CampaignNames, people: list[PersonView], archive: AliasArchive, only_new: bool) -> list[str]:
    """The keys of the names that belong to no person and wait for no review, in order of appearance."""
    owned = alias_owners(people)
    proposed = {name_key(alias.name) for person in archive.people for alias in person.names if alias.status == "pending"}
    skipped = owned.keys() | proposed | (set(archive.examined) if only_new else set())
    return [key for key in names.mentions if key not in skipped]


def link_messages(
    people: list[PersonView], names: CampaignNames, keys: list[str], project: Project, world: Slug,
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
        return intro(without_title(project.card(world, person.card.kind, person.card.id)))

    sources = {
        "persone": [
            {
                "numero": number, "nome": person.name, "alias": person.aliases,
                "scheda": {"players": "personaggio del giocatore", "characters": "PNG"}.get(
                    person.card.kind if person.card else "", "nessuna"),
                "presentazione": presentation(person),
            }
            for number, person in enumerate(people, start=1)
        ],
        "nomi_da_collegare": [
            {
                "nome": names.spelling[key],
                "compare_in": [{"chi": found.who, "testo": found.text} for found in names.mentions[key]],
            }
            for key in keys
        ],
        "ricordi": [
            {"numero": number, "png": names.memories[memory_id][0], "testo": names.memories[memory_id][1]}
            for number, memory_id in enumerate(memory_ids, start=1)
        ],
    }
    messages: list[ChatMessage] = [
        {"role": "system", "content": LINK_INSTRUCTIONS},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]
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
    for proposal in analysis.collegamenti:
        proposed = list(dict.fromkeys(key for key in map(name_key, proposal.nomi) if key in waiting))
        cited = [memory_texts[number - 1] for number in dict.fromkeys(proposal.ricordi) if number <= len(memory_texts)]
        if not proposed:
            reason = "Nessuno dei nomi è da collegare."
        elif proposal.persona > len(people):
            reason = "La persona indicata non esiste."
        elif proposal.persona == 0 and len(proposed) < 2:
            reason = "Una persona nuova raccoglie almeno due nomi."
        elif not cited:
            reason = "La proposta non cita ricordi approvati."
        else:
            if proposal.persona:
                person = stored_person(archive, people[proposal.persona - 1])
            else:
                person = Person(id=uuid4().hex)
                archive.people.append(person)
            for key in proposed:
                person.names.append(AliasName(
                    id=alias_id(person.id, names.spelling[key]), name=names.spelling[key], origin="model",
                    reason=proposal.motivo, memories=cited, created_at=now,
                ))
            waiting -= set(proposed)
            outcomes.append({"names": proposed, "outcome": "accepted"})
            continue
        outcomes.append({"names": proposal.nomi, "outcome": "rejected", "reason": reason})
    return outcomes


def find_name(archive: AliasArchive, name_id: str) -> tuple[Person, AliasName]:
    for person in archive.people:
        for alias in person.names:
            if alias.id == name_id:
                return person, alias
    raise HTTPException(status_code=404, detail="Alias non trovato.")


def check_free(people: list[PersonView], name: str) -> None:
    owner = alias_owners(people).get(name_key(name))
    if owner is not None:
        raise HTTPException(status_code=409, detail=f"«{name}» è già un alias di {owner.name}.")


def aliases_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/campaigns/{campaign_id}/aliases")
    running: set[str] = set()

    def state(campaign: Campaign, archive: AliasArchive, rejected: int = 0) -> AliasState:
        people = campaign_people(project, campaign.world, archive)
        names = campaign_names(project, campaign)
        return AliasState(
            people=people,
            unlinked=[names.spelling[key] for key in unlinked_names(names, people, archive, only_new=False)],
            rejected_proposals=rejected,
        )

    def person_of(campaign: Campaign, archive: AliasArchive, person_id: str) -> PersonView:
        person = next((person for person in campaign_people(project, campaign.world, archive) if person.id == person_id), None)
        if person is None:
            raise HTTPException(status_code=404, detail="Persona non trovata.")
        return person

    @router.get("")
    def get_aliases(campaign_id: Slug) -> AliasState:
        campaign = project.campaign(campaign_id)
        return state(campaign, read_aliases(project, campaign.world, campaign.id))

    @router.post("/link")
    def link(campaign_id: Slug, request: LinkRequest) -> AliasState:
        campaign = project.campaign(campaign_id)
        with ALIAS_LOCK:
            if campaign_id in running:
                raise HTTPException(status_code=409, detail="Il collegamento dei nomi è già in corso.")
            archive = read_aliases(project, campaign.world, campaign.id)
            people = campaign_people(project, campaign.world, archive)
            names = campaign_names(project, campaign)
            keys = unlinked_names(names, people, archive, only_new=not request.all)
            if not keys:
                return state(campaign, archive)
            running.add(campaign_id)
        try:
            profile = read_settings().memory
            messages, memory_texts = link_messages(people, names, keys, project, campaign.world)
            result = generate_structured_chat(provider_factory(profile), messages, LINK_SCHEMA)
            record = {"time": datetime.now(UTC).isoformat(timespec="seconds"), "task": "aliases",
                      "campaign": campaign_id, "model": profile.model,
                      "done_reason": result.done_reason, "response": result.content}
            if result.done_reason == "length":
                append_memory_log(project, record)
                raise ProviderError("La risposta di Memoria è stata troncata. Aumenta il limite di generazione.")
            try:
                analysis = LinkAnalysis.model_validate_json(result.content)
            except ValidationError as error:
                append_memory_log(project, record)
                raise ProviderError(UNREADABLE_ANALYSIS) from error
            with ALIAS_LOCK:
                latest = read_aliases(project, campaign.world, campaign.id)
                people = campaign_people(project, campaign.world, latest)
                still_unlinked = set(unlinked_names(names, people, latest, only_new=False))
                outcomes = apply_links(
                    analysis, people, names, [key for key in keys if key in still_unlinked], memory_texts, latest,
                )
                latest.examined = list(dict.fromkeys([*latest.examined, *keys]))
                append_memory_log(project, {**record, "proposals": outcomes})
                save_aliases(project, campaign.world, campaign.id, latest)
                rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
                return state(campaign, latest, rejected)
        finally:
            with ALIAS_LOCK:
                running.discard(campaign_id)

    @router.put("/names/{name_id}")
    def review_name(campaign_id: Slug, name_id: Slug, review: MemoryReview) -> AliasState:
        campaign = project.campaign(campaign_id)
        with ALIAS_LOCK:
            archive = read_aliases(project, campaign.world, campaign.id)
            _person, alias = find_name(archive, name_id)
            if alias.status == "dismissed" and review.status != "dismissed":
                raise HTTPException(status_code=409, detail="Questa proposta è già stata scartata.")
            if review.status == "approved" and alias.status != "approved":
                check_free(campaign_people(project, campaign.world, archive), alias.name)
            alias.status = review.status
            save_aliases(project, campaign.world, campaign.id, archive)
            return state(campaign, archive)

    @router.post("/people/{person_id}/names")
    def add_name(campaign_id: Slug, person_id: Slug, request: NewAlias) -> AliasState:
        campaign = project.campaign(campaign_id)
        with ALIAS_LOCK:
            archive = read_aliases(project, campaign.world, campaign.id)
            people = campaign_people(project, campaign.world, archive)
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
                raise HTTPException(status_code=404, detail="Alias non trovato.")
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
                raise HTTPException(status_code=422, detail="Scegli un'altra persona.")
            if source.card and target.card:
                raise HTTPException(status_code=422, detail="Due schede indicano due persone diverse.")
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
