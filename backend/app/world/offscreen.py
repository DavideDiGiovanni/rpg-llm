"""What the characters do off screen while story time passes, proposed by the Gioco profile."""

from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, StringConstraints

from app.core.models import Campaign, Session, Slug, TimeAdvance, TimeNote
from app.core.prompts import prompt_rules, prompt_text
from app.core.storage import NPC_NOTES, Project, without_title
from app.core.story_time import StoryDate
from app.core.tasks import whole_campaign
from app.i18n import AppError, Language, story_date_text, weather_text
from app.llm.memory_log import append_memory_log
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, MEMORY_FILE, read_scene_archive, save_archive
from app.memories.models import Intensity, MemoryEntry, MemoryText
from app.scenes.transcript import message_label
from app.world.aliases import card_owners, name_key
from app.world.news import CampaignNews
from app.world.state import (
    RECENT_EVENTS,
    WORLD_FACT_LENGTH,
    WORLD_LOCK,
    KnownBy,
    WorldEvent,
    WorldFact,
    facts_in_force,
    identifier,
    place_event,
    read_scene_world,
    save_world,
    supersede_pending,
)


SAME_DAY_LIMIT = 2
# With a note from the player, one action for each character the note describes.
NOTE_LIMIT = 8
# The last messages of the scene, so that the actions start from where it left the characters.
SCENE_ENDING_MESSAGES = 6
DAYS_LIMIT = 5


class OffscreenAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    who: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    text: MemoryText
    known_by: KnownBy
    situation: Annotated[str, StringConstraints(strip_whitespace=True, max_length=WORLD_FACT_LENGTH)]
    # How whoever acts remembers it, in the first person; empty when the player rewrote the action.
    memory: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    intensity: Intensity | None = None
    # The number of a secret the actor tells in the action, from known_secrets, and to whom, overhearers included.
    reveals: Annotated[int, Field(strict=True, gt=0)] | None = None
    told_to: Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]], Field(max_length=8)] = []
    # The event revealed, set by the app from reveals when the plan is proposed.
    revealed: Slug | None = None


class OffscreenPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    actions: Annotated[list[OffscreenAction], Field(max_length=NOTE_LIMIT)]


class OffscreenRequest(BaseModel):
    since: StoryDate
    note: TimeNote = ""
    advance: TimeAdvance | None = None
    # The actions the player dismissed from an earlier proposal: they did not happen.
    dismissed: Annotated[list[Annotated[str, StringConstraints(max_length=600)]], Field(max_length=20)] = []


class OffscreenResult(BaseModel):
    events: NonNegativeInt
    memories: NonNegativeInt


OFFSCREEN_SCHEMA = OffscreenPlan.model_json_schema()
del OFFSCREEN_SCHEMA["$defs"]["OffscreenAction"]["properties"]["revealed"]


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


def action_limit(since: StoryDate, until: StoryDate, note: str) -> int:
    if note:
        return NOTE_LIMIT
    return SAME_DAY_LIMIT if since.ordinal == until.ordinal else DAYS_LIMIT


def offscreen_messages(
    project: Project, session: Session, since: StoryDate, campaign: Campaign, note: str, language: Language,
    dismissed: list[str] | None = None,
) -> tuple[list[ChatMessage], list[str]]:
    """Build the request and return the names of the characters who may act."""
    until = campaign.date
    world = read_scene_world(project, session)
    facts = facts_in_force(world)
    secrets = known_secrets(project, session, since)
    owners = card_owners(project, session.cards)
    characters: list[dict[str, Any]] = []
    by_slug: dict[Slug, dict[str, Any]] = {}
    for slug, name in campaign_npcs(project, session).items():
        sheet = without_title(project.card(session.cards, slug, language))
        by_slug[slug] = {"name": name, "card": sheet}
        knows = [number for number, (_, knowers) in enumerate(secrets, start=1) if slug in knowers]
        if knows:
            by_slug[slug]["knows_secrets"] = knows
        characters.append(by_slug[slug])
    listed = {name_key(character["name"]) for character in characters}
    for fact in facts:
        if fact.kind != "character":
            continue
        # A situation recorded under an alias belongs to the character with that card.
        owner = by_slug.get(owners.get(name_key(fact.subject), ""))
        if owner is not None:
            owner.setdefault("situation", fact.text)
        elif name_key(fact.subject) not in listed:
            characters.append({"name": fact.subject, "situation": fact.text})
    sources = {
        "lore": project.world_card(session.cards),
        "locations": [entry.name for entry in project.locations(session.cards)],
        "characters": characters,
        "locations_in_force": {fact.subject: fact.text for fact in facts if fact.kind == "location"},
        "recent_events": [event.text for event in world.events if event.status == "approved"][-RECENT_EVENTS:],
        "known_secrets": [
            {"number": number, "text": event.text} for number, (event, _) in enumerate(secrets, start=1)
        ],
        "scene_ending": [
            {"role": message_label(message, authors=project.scene_authors(session)), "content": message.content}
            for message in session.messages[-SCENE_ENDING_MESSAGES:] if message.in_story
        ],
        "since": story_date_text(language, since),
        "until": story_date_text(language, until),
        "days_passed": until.ordinal - since.ordinal,
        "weather_on_arrival": weather_text(language, campaign.weather(until)),
        "player_note": note,
        **({"dismissed_actions": dismissed} if dismissed else {}),
        "max_actions": action_limit(since, until, note),
    }
    names = [character["name"] for character in characters]
    return json_request(prompt_rules("offscreen", language), sources), names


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
    messages, names = offscreen_messages(
        project, session, request.since, campaign, request.note, language, request.dismissed,
    )
    schema = deepcopy(OFFSCREEN_SCHEMA)
    if names:
        schema["$defs"]["OffscreenAction"]["properties"]["who"]["enum"] = names
    # Optional in the model, for actions the player rewrote; the model always writes them.
    schema["$defs"]["OffscreenAction"]["required"] = [
        *schema["$defs"]["OffscreenAction"]["required"], "memory", "intensity", "reveals", "told_to",
    ]
    plan, record = ask_structured(
        project, provider_factory, profile, messages, schema, OffscreenPlan,
        {"task": "offscreen", "session": session.id, "since": request.since.label(), "until": until.label()},
        context_too_small="error.offscreen.context_too_small", truncated="error.game_profile.truncated", retry_truncated=False,
    )
    append_memory_log(project, record)
    plan.actions = plan.actions[:action_limit(request.since, until, request.note)]
    secrets = known_secrets(project, session, request.since)
    for action in plan.actions:
        if action.reveals is not None and action.reveals <= len(secrets):
            action.revealed = secrets[action.reveals - 1][0].id
        else:
            action.reveals, action.told_to = None, []
    return plan


def action_actors(project: Project, session: Session) -> dict[str, Slug]:
    """The card of each acting name: the characters of the campaign by name, and by alias."""
    actors = {name.casefold(): slug for slug, name in campaign_npcs(project, session).items()}
    for key, slug in card_owners(project, session.cards).items():
        actors.setdefault(key, slug)
    return actors


def actor_of(actors: dict[str, Slug], name: str) -> Slug | None:
    return actors.get(name.casefold()) or actors.get(name_key(name))


def apply_offscreen(
    project: Project, session: Session, plan: OffscreenPlan, *, language: Language, date: StoryDate | None = None,
) -> OffscreenResult:
    """Record the confirmed actions as approved world events and facts, and as memories of the NPCs who acted."""
    if date is None:
        date = project.campaign(session.campaign).date
    day = date.ordinal
    now = datetime.now(UTC)
    by_name = action_actors(project, session)
    with WORLD_LOCK:
        world = read_scene_world(project, session)
        known = {event.id for event in world.events}
        facts = {fact.id for fact in world.facts}
        added = 0
        for action in plan.actions:
            event_id = identifier("fuori scena", action.text, str(day))
            actor = actor_of(by_name, action.who)
            if event_id not in known:
                told = [slug for name in action.told_to if (slug := actor_of(by_name, name))]
                revealed = action.revealed if action.revealed in known else None
                place_event(world.events, WorldEvent(
                    id=event_id, text=action.text, known_by=action.known_by, evidence=None, origin="offscreen",
                    status="approved", day=day, story_date=date,
                    place=project.card_data(session.cards, actor).home if actor else None,
                    witnesses=list(dict.fromkeys([*([actor] if actor else []), *told])),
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
        slug = actor_of(by_name, action.who)
        if slug is None:
            continue
        memory_id = identifier("fuori scena", slug, action.text, str(day))
        with ARCHIVE_LOCK:
            archive = read_scene_archive(project, session, slug)
            if any(entry.id == memory_id for entry in archive.entries):
                continue
            first_person = bool(action.memory)
            archive.entries.append(MemoryEntry(
                id=memory_id, text=action.memory or action.text, source=prompt_text("memory.lived", language),
                evidence=[], session=session.id, message_numbers=[], status="approved", origin="offscreen", day=day,
                story_date=date, voice="first" if first_person else "third",
                **({"intensity": action.intensity} if first_person and action.intensity else {}),
            ))
            save_archive(project, session.cards, slug, archive)
        remembered += 1
    return OffscreenResult(events=added, memories=remembered)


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
