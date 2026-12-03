import json
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.models import CardSource, Session, Slug, scene_character
from app.core.prompts import prompt_rules, prompt_text
from app.core.schemas import ProposalReview
from app.core.storage import Project, without_title
from app.core.tasks import CLAIMS
from app.i18n import AppError, Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, MemoryVoice, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, current_profile, locked_archive, read_archive, save_archive, scene_view
from app.memories.models import MemoryAnalysisResult, MemoryArchive, MemoryEntry, MemoryState, ProfileVersion
from app.training.collection import append_review
from app.world.aliases import PersonView, add_placeholder, alias_owners, campaign_people, name_key, read_aliases
from app.world.knowledge import prior_knowledge, public_face


PROFILE_MEMORY_LIMIT = 40
# A person named through the NPC, such as «mio padre»: the same words would name someone else for another NPC.
# A capitalized word after it is a name, as in «Mia Rossi».
RELATIVE_PERSON = re.compile(
    r"^(?i:(?:il|lo|la|i|gli|le|the)\s+)?(?i:mio|mia|miei|mie|tuo|tua|suo|sua|suoi|sue|my|your|his|her|their)\s+[^\W\d_A-ZÀ-Þ]",
)
ProfileText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=1000)]
Bond = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]


class ProfileProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: Literal["now", "relationship"]
    # Person and bond are required, so that structured output always fills them in.
    person: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]
    bond: Bond
    text: ProfileText
    memories: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=1, max_length=10)]


class ProfileAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposals: Annotated[list[ProfileProposal], Field(max_length=4)]


class ManualProfile(BaseModel):
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    bond: Bond = ""
    text: ProfileText


class ProfileEdit(BaseModel):
    text: ProfileText
    # None keeps the proposed bond; an empty one leaves the bond in force.
    bond: Bond | None = None


class ProfileReview(ProposalReview):
    expected_text: str | None = None


PROFILE_SCHEMA = ProfileAnalysis.model_json_schema()


def profile_memories(archive: MemoryArchive) -> list[MemoryEntry]:
    """The latest approved memories, those the profile analysis reads."""
    return [entry for entry in archive.entries if entry.status == "approved"][-PROFILE_MEMORY_LIMIT:]


def considered_memories(archive: MemoryArchive) -> set[str]:
    """The memories cited by the profile in force: those that have already shaped it."""
    return {memory for version in current_profile(archive) for memory in version.memories}


def profile_messages(
    npc: str, sheet: str, archive: MemoryArchive, language: Language, voice: MemoryVoice = "third",
    people: list[PersonView] | None = None, prior_knowledge: dict[str, str] | None = None,
    bonds_in_use: list[str] | None = None,
) -> tuple[list[ChatMessage], list[str]]:
    """Build the request and return the memory ids in the order the model sees them, numbered from 1."""
    approved = profile_memories(archive)
    profile = current_profile(archive)
    considered = considered_memories(archive)
    sources = {
        "npc": npc,
        "base_card": sheet,
        "known_people": [person.aliases for person in people or [] if person.aliases and npc not in person.aliases],
        **({"already_knew_of": prior_knowledge} if prior_knowledge else {}),
        "profile_in_force": {
            "now": next((version.text for version in profile if version.person is None), ""),
            "relationships": {
                version.person: {"bond": version.bond or "", "text": version.text}
                for version in profile if version.person is not None
            },
        },
        **({"bonds_in_use": bonds_in_use} if bonds_in_use else {}),
        "memories": [
            {"number": number, "text": entry.text, "source": entry.source, "new": entry.id not in considered}
            for number, entry in enumerate(approved, start=1)
        ],
    }
    instructions = prompt_rules("profile", language, voice=prompt_text(f"profile.voice_{voice}", language))
    messages: list[ChatMessage] = json_request(instructions, sources)
    return messages, [entry.id for entry in approved]


def profile_version_id(person: str | None, text: str, origin: str, bond: str | None = None) -> str:
    parts = [person, text, origin, *([bond] if bond else [])]
    return sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


def card_bonds(project: Project, cards: CardSource, character: Slug) -> dict[str, str]:
    """The bonds of the NPC's card, by the name of each person."""
    relations = project.card_data(cards, "characters", character).relations
    return {project.person_name(cards, relation): relation.bond for relation in relations if relation.bond}


def bonds_in_use(project: Project, cards: CardSource, archive: MemoryArchive) -> list[str]:
    """The bonds of every NPC card and of the NPC's profile, so that the model writes them the same way."""
    bonds = {
        relation.bond for entry in project.cast(cards, "characters")
        for relation in project.card_data(cards, "characters", entry.id).relations if relation.bond
    }
    bonds.update(version.bond for version in archive.profile if version.bond)
    return sorted(bonds, key=str.casefold)


def known_person(person: str, people: Iterable[str], owners: dict[str, PersonView]) -> str:
    """The spelling of a known person the name stands for, matched by name or by a campaign alias; else the name."""
    owner = owners.get(name_key(person))
    for known in people:
        if name_key(known) == name_key(person) or (owner is not None and owners.get(name_key(known)) is owner):
            return known
    return person


def same_text(first: str, second: str) -> bool:
    return " ".join(first.split()).casefold() == " ".join(second.split()).casefold()


def profile_versions(
    analysis: ProfileAnalysis, memory_ids: list[str], archive: MemoryArchive,
    owners: dict[str, PersonView] | None = None, voice: MemoryVoice = "third", card_bonds: dict[str, str] | None = None,
) -> tuple[list[ProfileVersion], list[dict[str, Any]]]:
    """Turn the model's proposals into pending versions and describe the outcome of each.

    A relationship takes the spelling of the one in force for the same person, so it replaces it. The bond in force
    is the profile's, else the card's: a proposal changes the text, the bond or both.
    """
    owners = owners or {}
    card_bonds = card_bonds or {}
    in_force = {version.person: version for version in current_profile(archive)}
    people = [person for person in in_force if person is not None]
    considered = considered_memories(archive)
    known = {version.id for version in archive.profile}
    now = datetime.now(UTC)
    versions: list[ProfileVersion] = []
    outcomes: list[dict[str, Any]] = []
    for proposal in analysis.proposals:
        person = (proposal.person or None) if proposal.section == "relationship" else None
        bond = (proposal.bond or None) if person is not None else None
        if person is not None:
            person = known_person(person, people, owners)
        current = in_force.get(person)
        current_bond = (current.bond if current else None) or card_bonds.get(known_person(person or "", card_bonds, owners))
        cited = [memory_ids[number - 1] for number in dict.fromkeys(proposal.memories) if number <= len(memory_ids)]
        identifier = profile_version_id(person, proposal.text, "model", bond)
        if proposal.section == "relationship" and person is None:
            reason = "A relationship needs the person."
        elif person is not None and RELATIVE_PERSON.match(person):
            reason = "The person is named in relation to the NPC."
        elif not cited:
            reason = "The proposal cites no approved memory."
        elif considered.issuperset(cited):
            reason = "The proposal cites no new memory."
        elif (
            current is not None and same_text(current.text, proposal.text)
            and same_text(bond or current_bond or "", current_bond or "")
        ):
            reason = "The text and the bond match the ones in force."
        elif identifier in known:
            reason = "The proposal is already in the archive."
        else:
            versions.append(ProfileVersion(
                id=identifier, person=person, text=proposal.text, bond=bond, bond_before=current_bond, memories=cited,
                origin="model",
                created_at=now, voice=voice,
            ))
            known.add(identifier)
            outcomes.append({"person": person, "bond": bond, "outcome": "accepted", "id": identifier})
            continue
        outcomes.append({"person": person, "outcome": "rejected", "reason": reason})
    return versions, outcomes


def profiles_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/profile")

    def npc_of(session: Session, character: Slug, language: Language) -> tuple[str, str]:
        sheet = without_title(project.card(session.cards, "characters", character, language))
        return project.npc_name(session, character), sheet

    def find_version(archive: MemoryArchive, version_id: Slug) -> ProfileVersion:
        version = next((version for version in archive.profile if version.id == version_id), None)
        if version is None:
            raise AppError("error.profile.version_not_found", status_code=404)
        return version

    @router.post("/analyze")
    def analyze_profile(session_id: Slug, character: Slug | None = None) -> MemoryAnalysisResult:
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MemoryAnalysisResult()
        key = ("profile", session.campaign, character)
        with CLAIMS.claim(key, session.campaign, "error.profile.update_running"):
            with ARCHIVE_LOCK:
                session = project.read(session_id)
                archive = read_archive(project, session, character)
            if not any(entry.status == "approved" for entry in archive.entries):
                raise AppError("error.profile.no_approved_memories", status_code=422)
            # Without new memories the profile in force already says all they say.
            if considered_memories(archive).issuperset(entry.id for entry in profile_memories(archive)):
                return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
            settings = read_settings()
            npc, sheet = npc_of(session, character, settings.language)
            profile = settings.memory
            people = campaign_people(project, session.cards, read_aliases(project, session.world, session.campaign))
            knower = public_face(project, session.cards, "characters", character)
            others = [entry.id for entry in project.cast(session.cards, "characters") if entry.id != character]
            messages, memory_ids = profile_messages(
                npc, sheet, archive, settings.language, settings.memory_voice, people,
                prior_knowledge(project, session.cards, knower, others), bonds_in_use(project, session.cards, archive),
            )
            bonds = card_bonds(project, session.cards, character)
            owners = alias_owners(people)
            analysis, record = ask_structured(
                project, provider_factory, profile, messages, PROFILE_SCHEMA, ProfileAnalysis,
                {"task": "profile", "session": session_id, "npc": npc, "character": character},
                shorten_language=settings.language, collecting=settings.memory_data_collection,
            )
            with ARCHIVE_LOCK:
                latest = read_archive(project, session, character)
                versions, outcomes = profile_versions(
                    analysis, memory_ids, latest, owners, settings.memory_voice, bonds,
                )
                record_analysis(project, {**record, "proposals": outcomes}, collecting=settings.memory_data_collection)
                if versions:
                    latest.profile.extend(versions)
                    save_archive(project, session, latest, character)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)

    @router.post("/manual")
    def edit_profile(session_id: Slug, edit: ManualProfile, character: Slug | None = None) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            now = datetime.now(UTC)
            archive.profile.append(ProfileVersion(
                id=profile_version_id(edit.person, edit.text, f"manual {now.isoformat()}", edit.bond), person=edit.person,
                text=edit.text, bond=(edit.bond or None) if edit.person else None, origin="manual", status="approved",
                created_at=now,
            ))
            save_archive(project, session, archive, character)
            state = scene_view(archive, session)
        if edit.person:
            add_placeholder(project, session.world, session.campaign, edit.person)
        return state

    @router.put("/{version_id}")
    def review_profile(
        session_id: Slug, version_id: Slug, review: ProfileReview, character: Slug | None = None,
    ) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            version = find_version(archive, version_id)
            if version.status == "dismissed" and review.status != "dismissed":
                raise AppError("error.proposal.dismissed", status_code=409)
            if review.status == "approved" and review.expected_text is not None and review.expected_text != version.text:
                raise AppError("error.profile.proposal_changed", status_code=409)
            changed = version.status != review.status
            if changed:
                version.status = review.status
                if review.status == "approved":
                    archive.profile.remove(version)
                    archive.profile.append(version)
                save_archive(project, session, archive, character)
            state = scene_view(archive, session)
        if changed and version.origin == "model" and read_settings().memory_data_collection:
            append_review(
                project, session=session.id, character=character, entry_id=version.id, by="tester",
                decision=review.status, task="profile", model_text=version.proposed_text or version.text,
                text=version.text, person=version.person, bond=version.bond,
            )
        if review.status == "approved" and version.person:
            add_placeholder(project, session.world, session.campaign, version.person)
        return state

    @router.patch("/{version_id}")
    def edit_profile_proposal(
        session_id: Slug, version_id: Slug, edit: ProfileEdit, character: Slug | None = None,
    ) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            version = find_version(archive, version_id)
            if version.status != "pending":
                raise AppError("error.profile.proposal_not_pending", status_code=409)
            bond = version.bond if edit.bond is None or version.person is None else edit.bond or None
            if version.text != edit.text or version.bond != bond:
                if version.text != edit.text:
                    version.proposed_text = version.proposed_text or version.text
                    version.text = edit.text
                version.bond = bond
                save_archive(project, session, archive, character)
            return scene_view(archive, session)

    return router
