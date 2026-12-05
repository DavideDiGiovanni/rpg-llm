"""New NPCs at the end of a scene: characters of the world state without a card become NPCs with memories."""

from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, StringConstraints

from app.core.cards import EVERYWHERE
from app.core.models import MessageIndex, ProjectDataError, Session, Slug, check_scene_size
from app.core.prompts import prompt_rules
from app.core.storage import Project
from app.core.tasks import CLAIMS
from app.i18n import AppError, Language
from app.llm.memory_log import append_memory_log
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.settings_api import interface_language
from app.llm.structured import ask_structured, json_request
from app.scenes.transcript import locate_quote, transcript_items
from app.world.aliases import (
    ALIAS_LOCK,
    AliasArchive,
    AliasName,
    CardLink,
    Person,
    PersonView,
    add_placeholder,
    alias_id,
    alias_owners,
    alias_pattern,
    campaign_people,
    card_person_id,
    name_key,
    plain,
    read_aliases,
    save_aliases,
)
from app.world.editor import EDITOR_LOCK, CharacterForm, FameForm, PublicForm, RelationForm, WorldCards
from app.world.state import WORLD_LOCK, facts_in_force, read_scene_world


# The messages kept before the first mention and after the last one, so that an entrance before the name is seen.
WINDOW_BEFORE = 6
WINDOW_AFTER = 3
ALIAS_LIMIT = 6


Subject = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
AliasText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


DraftLine = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
DraftText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1500)]


class QuotedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: PositiveInt
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class DraftFame(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # A location id from the request, or everywhere.
    area: str
    text: DraftText


class DraftRelation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Subject
    bond: DraftLine
    feeling: DraftLine


class DraftSheet(BaseModel):
    """The fields of an NPC card, as the World window edits them."""

    model_config = ConfigDict(extra="forbid")

    name: Subject
    intro: DraftLine
    appearance: DraftText
    personality: DraftText
    strengths: DraftLine
    weakness: DraftLine
    speech: DraftLine
    ambition: DraftLine
    goals: Annotated[list[DraftLine], Field(max_length=3)]
    fears: DraftLine
    commitments: Annotated[list[DraftLine], Field(max_length=3)]
    # A location id from the request, or null.
    home: str | None
    fame: Annotated[list[DraftFame], Field(max_length=3)]
    relations: Annotated[list[DraftRelation], Field(max_length=6)]


class SheetProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sheet: DraftSheet
    aliases: Annotated[list[AliasText], Field(max_length=ALIAS_LIMIT)]
    entrance: QuotedMessage
    exit: QuotedMessage | None


SHEET_SCHEMA = SheetProposal.model_json_schema()


class NpcCandidate(BaseModel):
    subject: str
    situation: str


class NpcSubject(BaseModel):
    subject: Subject


class NpcDraft(BaseModel):
    """A card to review, with the message from which the character is present and the reply in which they leave."""

    subject: str
    form: CharacterForm
    aliases: list[str]
    start: MessageIndex
    exit: MessageIndex | None


class NpcCreation(BaseModel):
    subject: Subject
    form: CharacterForm
    aliases: Annotated[list[AliasText], Field(max_length=ALIAS_LIMIT)] = []
    start: MessageIndex
    exit: MessageIndex | None = None
    expected_message_count: MessageIndex


class NpcCreated(BaseModel):
    character: Slug
    session: Session


def cardless_owner(people: list[PersonView], subject: str) -> PersonView | None:
    """The person the subject names, when that person has no card; None also when nobody owns the name."""
    owner = alias_owners(people).get(name_key(subject))
    return owner if owner is not None and owner.card is None else None


def npc_candidates(project: Project, session: Session) -> list[NpcCandidate]:
    """The characters of the world state, with an approved fact from this scene, who have no card and are no extras."""
    with WORLD_LOCK:
        world = read_scene_world(project, session)
    archive = read_aliases(project, session.world, session.campaign)
    people = campaign_people(project, session.cards, archive)
    owners = alias_owners(people)
    # A name waiting to be confirmed as another name of a character with a card is that character, not a new one.
    pending = {name_key(alias.name) for person in people if person.card for alias in person.names
               if alias.status == "pending"}
    from_scene = {
        name_key(fact.subject) for fact in world.facts
        if fact.kind == "character" and fact.status == "approved"
        and fact.evidence is not None and fact.evidence.session == session.id
    }
    candidates: dict[str, NpcCandidate] = {}
    for fact in facts_in_force(world):
        key = name_key(fact.subject)
        owner = owners.get(key)
        if (fact.kind != "character" or key not in from_scene or key in archive.extras or key in pending
                or (owner is not None and owner.card is not None)):
            continue
        candidates[key] = NpcCandidate(subject=fact.subject, situation=fact.text)
    return list(candidates.values())


def find_candidate(project: Project, session: Session, subject: str) -> NpcCandidate:
    found = next((item for item in npc_candidates(project, session) if name_key(item.subject) == name_key(subject)), None)
    if found is None:
        raise AppError("error.npcs.not_candidate", status_code=409, name=subject)
    return found


def mention_window(session: Session, keys: list[str]) -> tuple[int, int]:
    """The messages around those that name the character, or the whole scene when none does."""
    pattern = alias_pattern(keys)
    mentions = [
        index for index, message in enumerate(session.messages)
        if message.in_story and pattern is not None and pattern.search(plain(message.content))
    ]
    if not mentions:
        return 0, len(session.messages)
    return max(0, mentions[0] - WINDOW_BEFORE), min(len(session.messages), mentions[-1] + WINDOW_AFTER + 1)


def quoted_index(
    session: Session, quoted: QuotedMessage, start: int, end: int, allowed: Callable[[int], bool],
) -> int | None:
    """The message that the quote reproduces, trying the indicated one first, as long as it is allowed."""
    for index in [quoted.number - 1, *range(start, end)]:
        if (0 <= index < len(session.messages) and allowed(index)
                and locate_quote(quoted.quote, session.messages[index].content) is not None):
            return index
    return None


def can_start(session: Session, index: int) -> bool:
    return session.messages[index].in_story


def can_exit(session: Session, index: int, start: int) -> bool:
    message = session.messages[index]
    return message.role == "assistant" and message.in_story and index >= start


def draft_messages(
    project: Project, session: Session, candidate: NpcCandidate, keys: list[str], start: int, end: int,
    language: Language,
) -> list[ChatMessage]:
    pattern = alias_pattern(keys)
    with WORLD_LOCK:
        events = read_scene_world(project, session).events
    try:
        location = " › ".join(project.scene_location_names(session))
    except FileNotFoundError:
        location = session.location or ""
    sources = {
        "world": project.world_card(session.cards),
        "existing_names": [card.name for card in project.cast(session.cards)],
        "subject": candidate.subject,
        "situation": candidate.situation,
        "events": [
            event.text for event in events
            if event.status == "approved" and pattern is not None and pattern.search(plain(event.text))
        ],
        "scene_location": location,
        "world_locations": [
            {"id": folder.id, "name": " › ".join(project.location_names(session.cards, folder.id))}
            for folder in project.location_folders(session.cards)
        ],
        "transcript": transcript_items(session, start, end, authors=project.scene_authors(session)),
    }
    return json_request(prompt_rules("npc_draft", language), sources)


def sheet_schema(project: Project, session: Session) -> dict:
    """The draft schema, with the places limited to the world's locations."""
    schema = deepcopy(SHEET_SCHEMA)
    places = [folder.id for folder in project.location_folders(session.cards)]
    properties = schema["$defs"]["DraftSheet"]["properties"]
    properties["home"] = {"anyOf": [{"type": "string", "enum": places}, {"type": "null"}]} if places else {"type": "null"}
    schema["$defs"]["DraftFame"]["properties"]["area"]["enum"] = [*places, EVERYWHERE]
    return schema


def draft_npc(
    project: Project, session: Session, subject: str, profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], *, language: Language,
) -> NpcDraft:
    candidate = find_candidate(project, session, subject)
    people = campaign_people(project, session.cards, read_aliases(project, session.world, session.campaign))
    owner = cardless_owner(people, candidate.subject)
    keys = [name_key(candidate.subject), *(name_key(alias) for alias in (owner.aliases if owner else []))]
    start, end = mention_window(session, keys)
    messages = draft_messages(project, session, candidate, keys, start, end, language)
    proposal, record = ask_structured(
        project, provider_factory, profile, messages, sheet_schema(project, session), SheetProposal,
        {"task": "npc-sheet", "session": session.id, "subject": candidate.subject},
        context_too_small="error.npcs.context_too_small", truncated="error.game_profile.truncated",
    )
    entrance = quoted_index(session, proposal.entrance, start, end, lambda index: can_start(session, index))
    if entrance is None:
        entrance = next((index for index in range(start, end) if can_start(session, index)), start)
    leaving = None if proposal.exit is None else quoted_index(
        session, proposal.exit, start, end, lambda index: can_exit(session, index, entrance),
    )
    append_memory_log(project, {**record, "entrance": entrance, "exit": leaving})
    form = draft_form(project, session, proposal.sheet)
    aliases = [alias for alias in dict.fromkeys(proposal.aliases) if name_key(alias) not in {"", name_key(form.name)}]
    return NpcDraft(subject=candidate.subject, form=form, aliases=aliases, start=entrance, exit=leaving)


def draft_form(project: Project, session: Session, sheet: DraftSheet) -> CharacterForm:
    """The model's card as the fields of the World window.

    An NPC needs a place to live: when the model names none, the draft starts from the scene's location. A relation
    is linked to the card whose title is its name, when only one card has it.
    """
    places = {folder.id for folder in project.location_folders(session.cards)}
    home = sheet.home if sheet.home in places else session.location
    fame = [
        FameForm(place=None if entry.area == EVERYWHERE else entry.area, everywhere=entry.area == EVERYWHERE, text=entry.text)
        for entry in sheet.fame if entry.area == EVERYWHERE or entry.area in places
    ]
    titles: dict[str, list[CardLink]] = {}
    for card in project.cast(session.cards):
        titles.setdefault(name_key(card.name), []).append(CardLink(id=card.id))
    relations = []
    for relation in sheet.relations:
        cards = titles.get(name_key(relation.name), [])
        target = cards[0] if len(cards) == 1 else None
        relations.append(RelationForm(target=target, name=relation.name, bond=relation.bond, text=relation.feeling))
    return CharacterForm(
        name=sheet.name, intro=sheet.intro, appearance=sheet.appearance, personality=sheet.personality,
        strengths=sheet.strengths, weakness=sheet.weakness, speech=sheet.speech, ambition=sheet.ambition,
        goals=[goal for goal in sheet.goals if goal], fears=sheet.fears,
        commitments=[commitment for commitment in sheet.commitments if commitment],
        public=PublicForm(home=home, fame=fame), relations=relations,
    )


def link_card(archive: AliasArchive, people: list[PersonView], card: CardLink, title: str, names: list[str]) -> None:
    """Make the names aliases of the new card, taking over the person without a card who already had them.

    The people are those before the card existed; names that belong to someone else stay where they are.
    """
    owners = alias_owners(people)
    target: Person | None = None
    now = datetime.now(UTC)
    for name in names:
        owner = owners.get(name_key(name))
        if owner is not None and owner.card is None and target is None:
            target = next(person for person in archive.people if person.id == owner.id)
            target.card = card
            continue
        if owner is not None or name_key(name) == name_key(title):
            continue
        if target is None:
            target = Person(id=card_person_id(card), card=card)
            archive.people.append(target)
        if all(name_key(alias.name) != name_key(name) for alias in target.names):
            target.names.append(AliasName(
                id=alias_id(target.id, name), name=name, status="approved", origin="manual", created_at=now,
            ))


def create_npc(project: Project, session: Session, request: NpcCreation) -> NpcCreated:
    """Create the card, link its names and bring the NPC into the scene for the messages they lived."""
    if session.closed:
        raise AppError("error.scene.closed_open_new", status_code=409)
    if request.expected_message_count != len(session.messages):
        raise AppError("error.scene.changed", status_code=409)
    if request.start >= len(session.messages) or not can_start(session, request.start):
        raise AppError("error.scene.character_start_invalid", status_code=422)
    if request.exit is not None and (
            request.exit >= len(session.messages) or not can_exit(session, request.exit, request.start)):
        raise AppError("error.scene.character_exit_invalid", status_code=422)
    check_scene_size(len(session.characters) + 1)
    candidate = find_candidate(project, session, request.subject)
    # The editor's lock too: a save from the World window rewrites the cards of the people a character relates to.
    with EDITOR_LOCK, ALIAS_LOCK:
        archive = read_aliases(project, session.world, session.campaign)
        people = campaign_people(project, session.cards, archive)
        try:
            cards = WorldCards(project, session.world, interface_language(project.settings_path), session.cards)
            cards.validate_public(request.form.public)
            markdown = cards.render_character(cards.card_path(None, request.form.name), request.form)
            entry = project.create_cast_card(session.cards, markdown.strip())
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error
        card = CardLink(id=entry.id)
        link_card(archive, people, card, entry.name, [candidate.subject, *request.aliases])
        save_aliases(project, session.world, session.campaign, archive)
    session.add_character(entry.id, request.start)
    if request.exit is not None:
        session.remove_character(entry.id, request.exit + 1)
    session.updated_at = datetime.now(UTC)
    project.save(session)
    return NpcCreated(character=entry.id, session=session)


def npcs_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/npcs")

    def scene_claim(session_id: Slug):
        return CLAIMS.claim(("scene", session_id), project.read(session_id).campaign, "error.scene.busy")

    @router.get("")
    def candidates(session_id: Slug) -> list[NpcCandidate]:
        return npc_candidates(project, project.read(session_id))

    @router.post("/draft")
    def draft(session_id: Slug, request: NpcSubject) -> NpcDraft:
        settings = read_settings()
        return draft_npc(
            project, project.read(session_id), request.subject, settings.game, provider_factory,
            language=settings.language,
        )

    @router.post("", status_code=status.HTTP_201_CREATED)
    def create(session_id: Slug, request: NpcCreation) -> NpcCreated:
        with scene_claim(session_id):
            return create_npc(project, project.read(session_id), request)

    def set_aside(session_id: Slug, request: NpcSubject) -> tuple[Session, str]:
        """Never propose the character again; return the scene and the name as the world state writes it."""
        session = project.read(session_id)
        subject = find_candidate(project, session, request.subject).subject
        with ALIAS_LOCK:
            archive = read_aliases(project, session.world, session.campaign)
            if name_key(subject) not in archive.extras:
                archive.extras.append(name_key(subject))
                save_aliases(project, session.world, session.campaign, archive)
        return session, subject

    @router.post("/dismiss", status_code=status.HTTP_204_NO_CONTENT)
    def dismiss(session_id: Slug, request: NpcSubject) -> None:
        """Keep the character as an extra: a person without a card in the campaign, never proposed again."""
        session, subject = set_aside(session_id, request)
        add_placeholder(project, session.world, session.campaign, subject)

    @router.post("/discard", status_code=status.HTTP_204_NO_CONTENT)
    def discard(session_id: Slug, request: NpcSubject) -> None:
        """Never propose the character again, without making them a person of the campaign."""
        set_aside(session_id, request)

    return router
