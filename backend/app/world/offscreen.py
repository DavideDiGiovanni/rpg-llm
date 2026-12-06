"""What the characters do off screen while story time passes, proposed by the Gioco profile.

The app chooses who may act and numbers their open questions (`offscreen_cast`); each action follows some of them,
and may close the goals, commitments and requests it settles. Whoever takes part in an action remembers it too.
"""

from collections import Counter
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, StringConstraints

from app.core.models import Campaign, Session, Slug, TimeAdvance, TimeNote
from app.core.prompts import prompt_rules, prompt_text
from app.core.storage import NPC_NOTES, Project
from app.core.story_time import StoryDate
from app.core.tasks import whole_campaign
from app.i18n import AppError, Language, story_date_text, weather_text
from app.llm.memory_log import append_memory_log
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, MEMORY_FILE, read_scene_archive, save_archive
from app.memories.models import Intensity, MemoryEntry, MemoryText
from app.memories.now import ClosedItem, closed_text, update_card_data
from app.scenes.transcript import message_label
from app.world.aliases import card_owners, name_key
from app.world.news import CampaignNews
from app.world.offscreen_cast import (
    ACTIONS_PER_CHARACTER,
    NOTE_LIMIT,
    CardList,
    OffscreenCast,
    action_limit,
    offscreen_cast,
)
from app.world.state import (
    RECENT_EVENTS,
    WORLD_FACT_LENGTH,
    WORLD_LOCK,
    KnownBy,
    WorldEvent,
    WorldFact,
    identifier,
    place_event,
    read_scene_world,
    save_world,
    supersede_pending,
)


# The last messages of the scene, so that the actions start from where it left the characters.
SCENE_ENDING_MESSAGES = 6
SETTLED_LIMIT = 20

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
FirstPerson = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Outcome = Literal["advanced", "done", "failed", "dropped"]


class Follow(BaseModel):
    """An open question an action follows, or one the time passed settled, with what became of it."""

    model_config = ConfigDict(extra="forbid")

    question: Annotated[int, Field(strict=True, gt=0)]
    outcome: Outcome = "advanced"
    # Set by the app from the question when the plan is proposed: the question and whose it is, and for an item of a
    # card's list, the card and the list, so that a closing outcome takes it off.
    text: str = ""
    who: str = ""
    character: Slug | None = None
    card_list: CardList | None = None


class Participant(BaseModel):
    """Someone who took part in an action, and how they remember it."""

    model_config = ConfigDict(extra="forbid")

    who: Name
    memory: FirstPerson
    intensity: Intensity | None = None


class OffscreenAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    who: Name
    text: MemoryText
    known_by: KnownBy
    situation: Annotated[str, StringConstraints(strip_whitespace=True, max_length=WORLD_FACT_LENGTH)]
    # How whoever acts remembers it, in the first person; empty when the player rewrote the action.
    memory: FirstPerson = ""
    intensity: Intensity | None = None
    # The number of a secret the actor tells in the action, from known_secrets, and to whom, overhearers included.
    reveals: Annotated[int, Field(strict=True, gt=0)] | None = None
    told_to: Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]], Field(max_length=8)] = []
    follows: Annotated[list[Follow], Field(max_length=6)] = []
    participants: Annotated[list[Participant], Field(max_length=4)] = []
    # The location's id, empty for the actor's home; the day counted from the day time starts passing.
    place: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    day: Annotated[int, Field(ge=0)] = 0
    # Set by the app when the plan is proposed: the event revealed, and the date of the action.
    revealed: Slug | None = None
    when: StoryDate | None = None


class OffscreenPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actions: Annotated[list[OffscreenAction], Field(max_length=NOTE_LIMIT)]
    # The goals, commitments and requests the time passed settled without an action of their own.
    settled: Annotated[list[Follow], Field(max_length=SETTLED_LIMIT)] = []


class OffscreenRequest(BaseModel):
    since: StoryDate
    note: TimeNote = ""
    advance: TimeAdvance | None = None
    # The actions the player dismissed from an earlier proposal: they did not happen.
    dismissed: Annotated[list[Annotated[str, StringConstraints(max_length=600)]], Field(max_length=20)] = []


class OffscreenResult(BaseModel):
    events: NonNegativeInt
    memories: NonNegativeInt
    closed: NonNegativeInt = 0


def model_schema() -> dict[str, Any]:
    """The plan's schema for the model, without what the app sets, and with every property required."""
    schema = OffscreenPlan.model_json_schema()
    definitions = schema["$defs"]
    for name, keys in (("OffscreenAction", ("revealed", "when")), ("Follow", ("text", "who", "character", "card_list"))):
        for key in keys:
            del definitions[name]["properties"][key]
    for name in [name for name in definitions if name not in ("OffscreenAction", "Follow", "Participant")]:
        if definitions[name].get("type") == "object":
            del definitions[name]
    for definition in [schema, *definitions.values()]:
        if "properties" in definition:
            definition["required"] = list(definition["properties"])
    return schema


OFFSCREEN_SCHEMA = model_schema()


def known_secrets(project: Project, session: Session, today: StoryDate) -> list[tuple[WorldEvent, set[Slug]]]:
    """The latest events known only to some, each with who knows it: the secrets the characters may tell."""
    news = CampaignNews(project, session.cards, today)
    secrets = [
        (event, set(news.knowers(event.id))) for event in news.events
        if event.known_by in ("present", "secret") and news.knowers(event.id)
    ]
    return secrets[-RECENT_EVENTS:]


def campaign_npcs(project: Project, session: Session) -> dict[Slug, str]:
    """The NPCs with a sheet who already appeared in the campaign, by slug, with their display name."""
    slugs = set(session.characters)
    for scene in project.summaries():
        if scene.campaign == session.campaign:
            slugs.update(scene.characters)
    campaign_cast = project.campaign_dir(session.world, session.campaign) / "characters"
    # Every NPC has a card in the campaign: only those with memories or notes have been part of it.
    slugs.update(path.parent.name for name in (MEMORY_FILE, NPC_NOTES) for path in campaign_cast.glob(f"*/{name}"))
    paths = {slug: project.card_path(session.cards, slug) for slug in sorted(slugs)}
    return {slug: project.display_name(path) for slug, path in paths.items() if path.is_file()}


def scene_ending(project: Project, session: Session) -> list[dict[str, str]]:
    return [
        {"role": message_label(message, authors=project.scene_authors(session)), "content": message.content}
        for message in session.messages[-SCENE_ENDING_MESSAGES:] if message.in_story
    ]


def moment_scenes(project: Project, session: Session) -> list[Session]:
    """The scenes of the campaign played at the same moment as this one, closed before it, then this one: the time
    that passes starts from all of them."""
    if session.date is None:
        return [session]
    others = [
        project.read(scene.id) for scene in project.summaries()
        if scene.campaign == session.campaign and scene.id != session.id and scene.closed and scene.date == session.date
    ]
    return [*sorted(others, key=lambda scene: scene.updated_at), session]


def scene_endings(project: Project, session: Session) -> list[tuple[Session, list[dict[str, str]]]]:
    """Each scene of the moment with its last messages, when it has any."""
    return [(scene, ending) for scene in moment_scenes(project, session) if (ending := scene_ending(project, scene))]


def choose_cast(
    project: Project, session: Session, since: StoryDate, until: StoryDate, note: str, language: Language,
) -> OffscreenCast:
    world = read_scene_world(project, session)
    present = {
        slug for scene in moment_scenes(project, session) for slug in (*scene.characters, scene.played) if slug
    }
    endings = [
        prompt_text("offscreen.scene_ending", language, location=" › ".join(project.scene_location_names(scene)))
        for scene, _ in scene_endings(project, session)
    ]
    return offscreen_cast(
        project, session, world, campaign_npcs(project, session), since, until, note, present, endings, language,
    )


def offscreen_messages(
    project: Project, session: Session, since: StoryDate, campaign: Campaign, note: str, language: Language,
    dismissed: list[str] | None = None, cast: OffscreenCast | None = None,
) -> tuple[list[ChatMessage], OffscreenCast]:
    """Build the request, with the characters who may act."""
    until = campaign.date
    if cast is None:
        cast = choose_cast(project, session, since, until, note, language)
    world = read_scene_world(project, session)
    secrets = known_secrets(project, session, since)
    characters = deepcopy(cast.characters)
    for character in characters:
        slug = cast.slugs.get(character["name"])
        knows = [number for number, (_, knowers) in enumerate(secrets, start=1) if slug in knowers]
        if knows:
            character["knows_secrets"] = knows
    sources = {
        "lore": project.world_card(session.cards),
        "locations": [{"id": entry.id, "name": entry.name} for entry in project.locations(session.cards)],
        "scale": cast.scale,
        "characters": characters,
        "recent_events": [event.text for event in world.events if event.status == "approved"][-RECENT_EVENTS:],
        "known_secrets": [
            {"number": number, "text": event.text} for number, (event, _) in enumerate(secrets, start=1)
        ],
        **({"scene_endings": [
            {"number": number, "location": " › ".join(project.scene_location_names(scene)), "messages": ending}
            for number, (scene, ending) in zip(cast.scene_questions, scene_endings(project, session), strict=True)
        ]} if cast.scene_questions else {}),
        **({"player_note": {"number": cast.note_question, "text": note}} if cast.note_question else {}),
        "since": story_date_text(language, since),
        "until": story_date_text(language, until),
        "days_passed": until.ordinal - since.ordinal,
        "weather_on_arrival": weather_text(language, campaign.weather(until)),
        **({"dismissed_actions": dismissed} if dismissed else {}),
        "max_actions": action_limit(since, until, note),
        "max_actions_per_character": ACTIONS_PER_CHARACTER[cast.scale],
    }
    return json_request(prompt_rules("offscreen", language), sources), cast


def resolve(follow: Follow, cast: OffscreenCast) -> Follow | None:
    """The follow with its question filled in by the app; None for a question that does not exist."""
    question = cast.questions.get(follow.question)
    if question is None:
        return None
    card_list = question.card_list
    names = {slug: name for name, slug in cast.slugs.items()}
    return follow.model_copy(update={
        "text": question.text, "who": names.get(question.character or "", ""),
        "character": question.character if card_list else None, "card_list": card_list,
        "outcome": follow.outcome if card_list else "advanced",
    })


def action_date(day: int, since: StoryDate, until: StoryDate) -> StoryDate:
    """The date of an action on the given day of the time passed, between since and until."""
    days = until.ordinal - since.ordinal
    if day <= 0:
        return since if days else until
    if day >= days:
        return until
    return since.advance(day, until.moment)


def checked_plan(
    plan: OffscreenPlan, cast: OffscreenCast, since: StoryDate, until: StoryDate, note: str,
    secrets: list[tuple[WorldEvent, set[Slug]]], places: set[str],
) -> tuple[OffscreenPlan, int]:
    """Keep the actions that follow an open question, within the limits, with what the app sets; and the number
    of actions dropped."""
    kept: list[OffscreenAction] = []
    per_character: Counter[str] = Counter()
    dropped = 0
    for action in plan.actions[:action_limit(since, until, note)]:
        follows = [resolved for follow in action.follows if (resolved := resolve(follow, cast))]
        if not follows or per_character[action.who] >= ACTIONS_PER_CHARACTER[cast.scale]:
            dropped += 1
            continue
        per_character[action.who] += 1
        participants = {
            participant.who: participant for participant in action.participants
            if participant.who in cast.names and participant.who != action.who
        }
        update: dict[str, Any] = {
            "follows": follows, "participants": list(participants.values()),
            "place": action.place if action.place in places else "",
            "when": action_date(action.day, since, until),
        }
        if action.reveals is not None and action.reveals <= len(secrets):
            update["revealed"] = secrets[action.reveals - 1][0].id
        else:
            update |= {"reveals": None, "told_to": []}
        kept.append(action.model_copy(update=update))
    dropped += max(0, len(plan.actions) - action_limit(since, until, note))
    settled = [
        resolved for follow in plan.settled
        if (resolved := resolve(follow, cast)) and resolved.card_list and resolved.outcome != "advanced"
    ]
    return OffscreenPlan(actions=kept, settled=settled), dropped


def propose_offscreen(
    project: Project, session: Session, request: OffscreenRequest, profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], *, language: Language,
) -> OffscreenPlan:
    campaign = project.campaign(session.campaign)
    if request.advance is not None:
        if request.since != campaign.date:
            raise AppError("error.time.date_changed", status_code=409)
        campaign = campaign.model_copy(update={"date": request.advance.apply(campaign.date)})
    until = campaign.date
    if request.since.position >= until.position:
        return OffscreenPlan(actions=[])
    cast = choose_cast(project, session, request.since, until, request.note, language)
    if not cast.names:
        return OffscreenPlan(actions=[])
    messages, cast = offscreen_messages(
        project, session, request.since, campaign, request.note, language, request.dismissed, cast,
    )
    places = {entry.id for entry in project.locations(session.cards)}
    schema = deepcopy(OFFSCREEN_SCHEMA)
    definitions = schema["$defs"]
    definitions["OffscreenAction"]["properties"]["who"]["enum"] = cast.names
    definitions["Participant"]["properties"]["who"]["enum"] = cast.names
    definitions["OffscreenAction"]["properties"]["place"]["enum"] = ["", *sorted(places)]
    plan, record = ask_structured(
        project, provider_factory, profile, messages, schema, OffscreenPlan,
        {"task": "offscreen", "session": session.id, "since": request.since.label(), "until": until.label()},
        context_too_small="error.offscreen.context_too_small", truncated="error.game_profile.truncated", retry_truncated=False,
    )
    secrets = known_secrets(project, session, request.since)
    plan, dropped = checked_plan(plan, cast, request.since, until, request.note, secrets, places)
    append_memory_log(project, {**record, "scale": cast.scale, "cast": cast.names, "dropped": dropped})
    return plan


def action_actors(project: Project, session: Session) -> dict[str, Slug]:
    """The card of each acting name: the characters of the campaign by name, and by alias."""
    actors = {name.casefold(): slug for slug, name in campaign_npcs(project, session).items()}
    for key, slug in card_owners(project, session.cards).items():
        actors.setdefault(key, slug)
    return actors


def actor_of(actors: dict[str, Slug], name: str) -> Slug | None:
    return actors.get(name.casefold()) or actors.get(name_key(name))


def involved(project: Project, session: Session, plan: OffscreenPlan) -> set[Slug]:
    """The characters whose memories or card the plan changes: who acts, who takes part, whose questions close."""
    actors = action_actors(project, session)
    names = [name for action in plan.actions for name in (action.who, *(person.who for person in action.participants))]
    slugs = {slug for name in names if (slug := actor_of(actors, name))}
    return slugs | {follow.character for follow in closing(plan) if follow.character}


def closing(plan: OffscreenPlan) -> list[Follow]:
    follows = [*(follow for action in plan.actions for follow in action.follows), *plan.settled]
    return [follow for follow in follows if follow.card_list and follow.character and follow.outcome != "advanced"]


def remember(
    project: Project, session: Session, slug: Slug, text: str, memory: str, intensity: Intensity | None,
    date: StoryDate, language: Language,
) -> bool:
    """Add what the character lived off screen to its approved memories; False when it already has it."""
    day = date.ordinal
    memory_id = identifier("fuori scena", slug, text, str(day))
    with ARCHIVE_LOCK:
        archive = read_scene_archive(project, session, slug)
        if any(entry.id == memory_id for entry in archive.entries):
            return False
        first_person = bool(memory)
        archive.entries.append(MemoryEntry(
            id=memory_id, text=memory or text, source=prompt_text("memory.lived", language),
            evidence=[], session=session.id, message_numbers=[], status="approved", origin="offscreen", day=day,
            story_date=date, voice="first" if first_person else "third",
            **({"intensity": intensity} if first_person and intensity else {}),
        ))
        save_archive(project, session.cards, slug, archive)
    return True


def close_questions(
    project: Project, session: Session, plan: OffscreenPlan, date: StoryDate, language: Language,
) -> int:
    """Take the goals, commitments and requests the plan settled off their characters' cards, noting what became of
    each in the card's history."""
    by_character: dict[Slug, list[Follow]] = {}
    for follow in closing(plan):
        assert follow.character is not None
        by_character.setdefault(follow.character, []).append(follow)
    closed = 0
    for character, follows in by_character.items():
        if not project.card_path(session.cards, character).is_file():
            continue
        data = project.card_data(session.cards, character)
        update: dict[str, list[str]] = {}
        notes: list[str] = []
        for follow in follows:
            assert follow.card_list is not None
            items = update.get(follow.card_list, list(getattr(data, follow.card_list)))
            if follow.text in items:
                items.remove(follow.text)
                update[follow.card_list] = items
                notes.append(closed_text(ClosedItem(item=follow.text, outcome=follow.outcome), language))
        if not update:
            continue
        with ARCHIVE_LOCK:
            archive = read_scene_archive(project, session, character)
            if update_card_data(
                project, session.cards, character, archive, update, session=session.id, story_date=date, closed=notes,
            ):
                save_archive(project, session.cards, character, archive)
                closed += len(notes)
    return closed


def apply_offscreen(
    project: Project, session: Session, plan: OffscreenPlan, *, language: Language, date: StoryDate | None = None,
) -> OffscreenResult:
    """Record the confirmed actions as approved world events and facts, as memories of who acted and took part, and
    take the questions they settled off the cards."""
    if date is None:
        date = project.campaign(session.campaign).date
    now = datetime.now(UTC)
    by_name = action_actors(project, session)
    with WORLD_LOCK:
        world = read_scene_world(project, session)
        known = {event.id for event in world.events}
        facts = {fact.id for fact in world.facts}
        added = 0
        for action in plan.actions:
            when = action.when or date
            event_id = identifier("fuori scena", action.text, str(when.ordinal))
            actor = actor_of(by_name, action.who)
            if event_id not in known:
                told = [slug for name in action.told_to if (slug := actor_of(by_name, name))]
                taking_part = [slug for person in action.participants if (slug := actor_of(by_name, person.who))]
                revealed = action.revealed if action.revealed in known else None
                place_event(world.events, WorldEvent(
                    id=event_id, text=action.text, known_by=action.known_by, evidence=None, origin="offscreen",
                    status="approved", day=when.ordinal, story_date=when,
                    place=action.place or (project.card_data(session.cards, actor).home if actor else None),
                    witnesses=list(dict.fromkeys([*([actor] if actor else []), *taking_part, *told])),
                    reveals=revealed, teller=actor if revealed else None,
                ))
                known.add(event_id)
                added += 1
            fact_id = identifier("fuori scena", event_id, action.who, action.situation)
            if action.situation and fact_id not in facts:
                supersede_pending(world.facts, "character", action.who)
                world.facts.append(WorldFact(
                    id=fact_id, kind="character",
                    subject=action.who, text=action.situation, origin="offscreen", status="approved", created_at=now,
                ))
                facts.add(fact_id)
        save_world(project, session.cards, world)

    remembered = 0
    for action in plan.actions:
        when = action.when or date
        lived = [(action.who, action.memory, action.intensity)]
        lived += [(person.who, person.memory, person.intensity) for person in action.participants]
        for name, memory, intensity in lived:
            slug = actor_of(by_name, name)
            if slug is not None and remember(project, session, slug, action.text, memory, intensity, when, language):
                remembered += 1
    closed = close_questions(project, session, plan, date, language)
    return OffscreenResult(events=added, memories=remembered, closed=closed)


def offscreen_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/offscreen")

    @router.post("")
    def propose(session_id: Slug, request: OffscreenRequest) -> OffscreenPlan:
        with whole_campaign(project.read(session_id).campaign):
            settings = read_settings()
            return propose_offscreen(
                project, project.read(session_id), request, settings.game, provider_factory, language=settings.language,
            )

    @router.post("/apply")
    def apply(session_id: Slug, plan: OffscreenPlan) -> OffscreenResult:
        with whole_campaign(project.read(session_id).campaign):
            return apply_offscreen(project, project.read(session_id), plan, language=read_settings().language)

    return router
