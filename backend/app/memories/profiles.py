import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.cards import CardData
from app.core.models import CardSource, Session, Slug, scene_character
from app.core.prompts import prompt_rules
from app.core.schemas import ProposalReview
from app.core.storage import Project, without_title
from app.core.story_time import StoryDate
from app.core.tasks import CLAIMS
from app.i18n import AppError, Language, story_date_text, translate
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import (
    ARCHIVE_LOCK,
    current_profile,
    locked_archive,
    read_scene_archive,
    save_archive,
    scene_view,
    time_ago,
)
from app.memories.edits import add_profile_version
from app.memories.models import (
    CARD_SECTIONS,
    Bond,
    ManualProfile,
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryEntry,
    MemoryState,
    ProfileRun,
    ProfileSection,
    ProfileText,
    ProfileVersion,
    profile_version_id,
)
from app.memories.now import (
    NOW_FIELDS,
    ClosedItem,
    NowUpdate,
    card_section,
    change_card_section,
    undo_change,
    update_card_data,
)
from app.scenes.transcript import message_label
from app.training.collection import append_review
from app.world.aliases import PersonView, add_placeholder, alias_owners, campaign_people, name_key, read_aliases
from app.world.knowledge import prior_knowledge, public_face


PROFILE_MEMORY_LIMIT = 40
# The last messages of the scene the update reads, for the questions still waiting for an answer.
SCENE_END_MESSAGES = 8
# A person named through the NPC, such as «mio padre»: the same words would name someone else for another NPC.
# A capitalized word after it is a name, as in «Mia Rossi».
RELATIVE_PERSON = re.compile(
    r"^(?i:(?:il|lo|la|i|gli|le|the)\s+)?(?i:mio|mia|miei|mie|tuo|tua|suo|sua|suoi|sue|my|your|his|her|their)\s+[^\W\d_A-ZÀ-Þ]",
)
logger = logging.getLogger(__name__)


class ProfileProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section: ProfileSection
    # Person and bond are required, so that structured output always fills them in.
    person: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]
    bond: Bond
    text: ProfileText
    memories: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=1, max_length=10)]


class ProfileAnalysis(BaseModel):
    """The character's «Now», applied at once, and the proposals that wait for approval."""

    model_config = ConfigDict(extra="forbid")

    now: NowUpdate
    proposals: Annotated[list[ProfileProposal], Field(max_length=4)]


class ProfileEdit(BaseModel):
    text: ProfileText
    # None keeps the proposed bond; an empty one leaves the bond in force.
    bond: Bond | None = None


class ProfileReview(ProposalReview):
    expected_text: str | None = None


PROFILE_SCHEMA = ProfileAnalysis.model_json_schema()


def profile_memories(archive: MemoryArchive) -> list[MemoryEntry]:
    """The latest approved memories, those the profile update reads."""
    return [entry for entry in archive.entries if entry.status == "approved"][-PROFILE_MEMORY_LIMIT:]


def unread(archive: MemoryArchive) -> list[MemoryEntry]:
    """The approved memories the profile update has not read yet."""
    read = set(archive.profile_read)
    return [entry for entry in profile_memories(archive) if entry.id not in read]


@dataclass(frozen=True)
class ProfileSources:
    """What the update knows of the character besides its memories."""

    npc: str
    card: str
    data: CardData
    today: StoryDate | None = None
    people: list[PersonView] = field(default_factory=list)
    prior_knowledge: dict[str, str] = field(default_factory=dict)
    bonds_in_use: list[str] = field(default_factory=list)
    scene_end: list[dict[str, str]] = field(default_factory=list)
    # The sections of the card the model may propose to change, with their text in force.
    sections: dict[str, str] = field(default_factory=dict)


def profile_messages(
    sources: ProfileSources, archive: MemoryArchive, language: Language,
) -> tuple[list[ChatMessage], list[str]]:
    """Build the request and return the memory ids in the order the model sees them, numbered from 1."""
    approved = profile_memories(archive)
    read = set(archive.profile_read)
    npc = sources.npc
    request = {
        "npc": npc,
        **({"today": story_date_text(language, sources.today)} if sources.today else {}),
        "card": sources.card,
        "now_in_force": {key: getattr(sources.data, key) for key in NOW_FIELDS},
        "known_people": [person.aliases for person in sources.people if person.aliases and npc not in person.aliases],
        **({"already_knew_of": sources.prior_knowledge} if sources.prior_knowledge else {}),
        "relationships_in_force": {
            version.person: {"bond": version.bond or "", "text": version.text}
            for version in current_profile(archive)
        },
        **({"bonds_in_use": sources.bonds_in_use} if sources.bonds_in_use else {}),
        "memories": [
            {
                "number": number,
                **({"when": time_ago(entry.story_date, sources.today, language)}
                   if sources.today and entry.story_date else {}),
                "text": entry.text, "source": entry.source, "new": entry.id not in read,
            }
            for number, entry in enumerate(approved, start=1)
        ],
        **({"scene_end": sources.scene_end} if sources.scene_end else {}),
        "may_propose": ["relationship", *sources.sections],
        **({"card_sections": sources.sections} if sources.sections else {}),
    }
    messages: list[ChatMessage] = json_request(prompt_rules("profile", language), request)
    return messages, [entry.id for entry in approved]


def card_bonds(project: Project, cards: CardSource, character: Slug) -> dict[str, str]:
    """The bonds of the NPC's card, by the name of each person."""
    relations = project.card_data(cards, character).relations
    return {project.person_name(cards, relation): relation.bond for relation in relations if relation.bond}


def bonds_in_use(project: Project, cards: CardSource, archive: MemoryArchive) -> list[str]:
    """The bonds of every NPC card and of the NPC's profile, so that the model writes them the same way."""
    bonds = {
        relation.bond for entry in project.cast(cards)
        for relation in project.card_data(cards, entry.id).relations if relation.bond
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
    proposals: list[ProfileProposal], memory_ids: list[str], archive: MemoryArchive,
    owners: dict[str, PersonView] | None = None, card_bonds: dict[str, str] | None = None,
) -> tuple[list[ProfileVersion], list[dict[str, Any]]]:
    """Turn the model's proposals into pending versions and describe the outcome of each.

    A relationship takes the spelling of the one in force for the same person, so it replaces it. The bond in force
    is the profile's, else the card's: a proposal changes the text, the bond or both.
    """
    owners = owners or {}
    card_bonds = card_bonds or {}
    in_force = {version.person: version for version in current_profile(archive)}
    people = [person for person in in_force if person is not None]
    read = set(archive.profile_read)
    known = {version.id for version in archive.profile}
    now = datetime.now(UTC)
    versions: list[ProfileVersion] = []
    outcomes: list[dict[str, Any]] = []
    for proposal in proposals:
        person = proposal.person or None
        bond = (proposal.bond or None) if person is not None else None
        if person is not None:
            person = known_person(person, people, owners)
        current = in_force.get(person)
        current_bond = (current.bond if current else None) or card_bonds.get(known_person(person or "", card_bonds, owners))
        cited = [memory_ids[number - 1] for number in dict.fromkeys(proposal.memories) if number <= len(memory_ids)]
        identifier = profile_version_id(person, proposal.text, "model", bond)
        if person is None:
            reason = "A relationship needs the person."
        elif person is not None and RELATIVE_PERSON.match(person):
            reason = "The person is named in relation to the NPC."
        elif not cited:
            reason = "The proposal cites no approved memory."
        elif read.issuperset(cited):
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
                created_at=now, voice="first",
            ))
            known.add(identifier)
            outcomes.append({"person": person, "bond": bond, "outcome": "accepted", "id": identifier})
            continue
        outcomes.append({"person": person, "outcome": "rejected", "reason": reason})
    return versions, outcomes


def proposable_sections(archive: MemoryArchive) -> list[ProfileSection]:
    """The sections of the card the new memories are strong enough to change.

    Ambition, fears and body need an indelible new memory or two strong ones; a turn of character needs indelible
    memories from two scenes, one of them new. Off-screen memories, summaries of what the character did, do not count.
    """
    lived = [entry for entry in profile_memories(archive) if entry.origin != "offscreen"]
    read = set(archive.profile_read)
    new = [entry for entry in lived if entry.id not in read]
    indelible = [entry for entry in lived if entry.intensity == "indelible"]
    new_indelible = any(entry.id not in read for entry in indelible)
    sections: list[ProfileSection] = []
    if new_indelible or sum(entry.intensity == "strong" for entry in new) >= 2:
        sections += ["ambition", "fears", "appearance"]
    if new_indelible and len({entry.session or entry.id for entry in indelible}) >= 2:
        sections.append("personality")
    return sections


def card_versions(
    proposals: list[ProfileProposal], memory_ids: list[str], archive: MemoryArchive, sections: dict[str, str],
) -> tuple[list[ProfileVersion], list[dict[str, Any]]]:
    """Turn the model's proposals for the card into pending versions; sections maps each proposable section to its
    text in force."""
    read = set(archive.profile_read)
    known = {version.id for version in archive.profile}
    versions: list[ProfileVersion] = []
    outcomes: list[dict[str, Any]] = []
    for proposal in proposals:
        cited = [memory_ids[number - 1] for number in dict.fromkeys(proposal.memories) if number <= len(memory_ids)]
        identifier = profile_version_id(proposal.section, proposal.text, "model")
        current = sections.get(proposal.section)
        if current is None:
            reason = "The new memories are not strong enough to change this section."
        elif not cited or read.issuperset(cited):
            reason = "The proposal cites no new memory."
        elif same_text(current, proposal.text):
            reason = "The text matches the one in force."
        elif identifier in known:
            reason = "The proposal is already in the archive."
        else:
            versions.append(ProfileVersion(
                id=identifier, section=proposal.section, text=proposal.text, text_before=current, memories=cited,
                origin="model", created_at=datetime.now(UTC), voice="first",
            ))
            known.add(identifier)
            outcomes.append({"section": proposal.section, "outcome": "accepted", "id": identifier})
            continue
        outcomes.append({"section": proposal.section, "outcome": "rejected", "reason": reason})
    return versions, outcomes


def scene_end(project: Project, session: Session) -> list[dict[str, str]]:
    """The last messages of the scene, with who wrote each."""
    authors = project.scene_authors(session)
    return [
        {"role": message_label(message, authors=authors), "content": message.content}
        for message in session.messages if message.in_story
    ][-SCENE_END_MESSAGES:]


def closed_text(item: ClosedItem, language: Language) -> str:
    return f"{item.item} ({translate(language, f'card_history.{item.outcome}')})"


def update_profile(
    project: Project, settings: Settings, provider_factory: Callable[[GameProfile], ChatProvider], session: Session,
    character: Slug, *, again: bool = False, with_scene: bool = True,
) -> MemoryAnalysisResult:
    """Rewrite how the character is now on its campaign card and propose its relationships, from the memories it has
    not read yet; with_scene, the end of the scene shows what still waits for an answer.

    Again first takes back the scene's last update: its change of the card, the memories it read and the proposals
    still pending.
    """
    with ARCHIVE_LOCK:
        archive = read_scene_archive(project, session, character)
        if again:
            take_back(project, session, character, archive)
            save_archive(project, session.cards, character, archive)
    if not unread(archive):
        return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
    language = settings.language
    people = campaign_people(project, session.cards, read_aliases(project, session.world, session.campaign))
    knower = public_face(project, session.cards, character)
    others = [entry.id for entry in project.cast(session.cards) if entry.id != character]
    card = project.read_card(session.cards, character)
    sources = ProfileSources(
        sections={section: card_section(card, section) for section in proposable_sections(archive)},
        npc=project.npc_name(session, character),
        card=without_title(project.card(session.cards, character, language, now=False)),
        data=project.card_data(session.cards, character), today=session.date, people=people,
        prior_knowledge=prior_knowledge(project, session.cards, knower, others),
        bonds_in_use=bonds_in_use(project, session.cards, archive),
        scene_end=scene_end(project, session) if with_scene else [],
    )
    messages, memory_ids = profile_messages(sources, archive, language)
    analysis, record = ask_structured(
        project, provider_factory, settings.memory, messages, PROFILE_SCHEMA, ProfileAnalysis,
        {"task": "profile", "session": session.id, "npc": sources.npc, "character": character},
        shorten_language=language, collecting=settings.memory_data_collection,
    )
    with ARCHIVE_LOCK:
        latest = read_scene_archive(project, session, character)
        relationships = [proposal for proposal in analysis.proposals if proposal.section == "relationship"]
        versions, outcomes = profile_versions(
            relationships, memory_ids, latest, alias_owners(people), card_bonds(project, session.cards, character),
        )
        changes, card_outcomes = card_versions(
            [proposal for proposal in analysis.proposals if proposal.section != "relationship"], memory_ids, latest,
            sources.sections,
        )
        versions += changes
        outcomes += card_outcomes
        read = [memory for memory in memory_ids if memory not in set(latest.profile_read)]
        change = update_card_data(
            project, session.cards, character, latest, analysis.now.fields(), session=session.id,
            story_date=session.date, memories=read, closed=[closed_text(item, language) for item in analysis.now.closed],
        )
        record_analysis(project, {
            **record, "proposals": outcomes, "now": analysis.now.model_dump(), "card_changed": change is not None,
        }, collecting=settings.memory_data_collection)
        latest.profile.extend(versions)
        latest.profile_read = [*latest.profile_read, *read]
        latest.profile_run = ProfileRun(session=session.id, read=read, change=change.id if change else None)
        save_archive(project, session.cards, character, latest)
    rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
    return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)


def take_back(project: Project, session: Session, character: Slug, archive: MemoryArchive) -> None:
    """Undo the scene's last profile update, so that it can run again, and drop the model's pending proposals."""
    archive.profile = [
        version for version in archive.profile if not (version.origin == "model" and version.status == "pending")
    ]
    run = archive.profile_run
    if run is None or run.session != session.id:
        return
    if run.change is not None and archive.card_history and archive.card_history[-1].id == run.change:
        undo_change(project, session.cards, character, archive, run.change)
    taken = set(run.read)
    archive.profile_read = [memory for memory in archive.profile_read if memory not in taken]
    archive.profile_run = None


def update_after_offscreen(
    project: Project, settings: Settings, provider_factory: Callable[[GameProfile], ChatProvider], session: Session,
    characters: Iterable[Slug],
) -> None:
    """Rewrite how the characters who acted off-screen are now; a failure leaves their card as it was."""
    for character in characters:
        try:
            update_profile(project, settings, provider_factory, session, character, with_scene=False)
        except Exception:
            logger.exception("Could not update how %s is now after the off-screen actions.", character)


def profiles_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/profile")

    def find_version(archive: MemoryArchive, version_id: Slug) -> ProfileVersion:
        version = next((version for version in archive.profile if version.id == version_id), None)
        if version is None:
            raise AppError("error.profile.version_not_found", status_code=404)
        return version

    def apply_to_card(
        session: Session, character: Slug, archive: MemoryArchive, version: ProfileVersion, status: str,
    ) -> None:
        """Approving a change of the card writes it there; taking the approval back undoes it, if it is the latest."""
        if status == "approved":
            change = change_card_section(
                project, session.cards, character, archive, version.section, version.text, read_settings().language,
                memories=version.memories,
            )
            version.change = change.id if change else None
        elif version.status == "approved" and version.change is not None:
            undo_change(project, session.cards, character, archive, version.change)
            version.change = None

    @router.post("/analyze")
    def analyze_profile(session_id: Slug, character: Slug | None = None, again: bool = False) -> MemoryAnalysisResult:
        """Update how the character is now and propose its relationships; again first takes back the last update."""
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MemoryAnalysisResult()
        with CLAIMS.claim(("profile", session.campaign, character), session.campaign, "error.profile.update_running"):
            archive = read_scene_archive(project, session, character)
            if not any(entry.status == "approved" for entry in archive.entries):
                raise AppError("error.profile.no_approved_memories", status_code=422)
            return update_profile(project, read_settings(), provider_factory, session, character, again=again)

    @router.post("/manual")
    def edit_profile(session_id: Slug, edit: ManualProfile, character: Slug | None = None) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            add_profile_version(archive, edit.person, edit.text, edit.bond)
            save_archive(project, session.cards, character, archive)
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
                if version.section in CARD_SECTIONS:
                    apply_to_card(session, character, archive, version, review.status)
                version.status = review.status
                if review.status == "approved":
                    archive.profile.remove(version)
                    archive.profile.append(version)
                save_archive(project, session.cards, character, archive)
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
                save_archive(project, session.cards, character, archive)
            return scene_view(archive, session)

    return router
