"""What each character knows of the world's events, computed by the app and never stored.

An event is known by its witnesses from its date. A public event reaches whoever lives around its place from the next
day, a loud one also the whole outermost area a few days later. An event that tells an earlier one passes it on: whoever
knows the telling knows what was told, from the teller. The rumors of the locations' cards are public events of the
campaign's first day.
"""

from dataclasses import dataclass
from functools import partial
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.models import CardSource, LocationId, Session, Slug
from app.core.prompts import prompt_text
from app.core.storage import Project
from app.core.story_time import MOMENTS, StoryDate
from app.i18n import Language
from app.memories.archive import sentence, time_ago
from app.world.state import WorldArchive, WorldEvent, identifier, outer_place, read_world


How = Literal["seen", "told", "heard"]
# Days after an event when a loud one has reached the whole outermost area.
LOUD_DAYS = 3
# How long what a character heard stays news.
NEWS_DAYS = 14
NEWS_LIMIT = 3
HEARD_LIMIT = 3
RUMOR_LIMIT = 2
FIRST_DAY = StoryDate()


@dataclass(frozen=True)
class Knowing:
    since: StoryDate
    how: How
    # Who told it, for an event learned from someone.
    source: Slug | None = None


Knowledge = dict[str, dict[Slug, Knowing]]


def lives_in(home: str | None, area: LocationId | None) -> bool:
    return home is not None and area is not None and (home == area or home.startswith(f"{area}/"))


def later(date: StoryDate, days: int) -> StoryDate:
    return date.advance(days, MOMENTS[0]) if days else date


def rumor_events(project: Project, cards: CardSource) -> list[WorldEvent]:
    """The rumors of the campaign's locations, as public events of its first day."""
    events = []
    for location in project.locations(cards):
        for rumor in project.location_rumors(cards, location.id):
            events.append(WorldEvent(
                id=identifier("rumor", location.id, rumor), text=rumor, known_by="public", evidence=None,
                origin="world", status="approved", day=FIRST_DAY.ordinal, story_date=FIRST_DAY, place=location.id,
            ))
    return events


def campaign_events(project: Project, cards: CardSource, archive: WorldArchive) -> list[WorldEvent]:
    """The approved events of the campaign, the locations' rumors first."""
    return [*rumor_events(project, cards), *(event for event in archive.events if event.status == "approved")]


def homes(project: Project, cards: CardSource) -> dict[Slug, str | None]:
    return {entry.id: project.card_data(cards, entry.id).home for entry in project.cast(cards)}


def learn(known: dict[Slug, Knowing], character: Slug, knowing: Knowing) -> None:
    """Keep the earliest way the character learned the event, the most direct on the same day."""
    current = known.get(character)
    order = ("seen", "told", "heard")
    if current is None or (knowing.since.position, order.index(knowing.how)) < (
        current.since.position, order.index(current.how)
    ):
        known[character] = knowing


def knowledge(events: list[WorldEvent], residents: dict[Slug, str | None], today: StoryDate) -> Knowledge:
    """Who knows each event by today, and since when and how."""
    result: Knowledge = {}
    for event in events:
        date = event.date or FIRST_DAY
        known: dict[Slug, Knowing] = {}
        for witness in event.witnesses:
            learn(known, witness, Knowing(date, "seen"))
        if event.known_by in ("public", "loud"):
            # The world's rumors are already talked about on the first day.
            reach = [(outer_place(event.place), 0 if event.origin == "world" else 1)]
            if event.known_by == "loud":
                reach.append((event.place.split("/", 1)[0] if event.place else None, LOUD_DAYS))
            for area, days in reach:
                since = later(date, days)
                if since.ordinal > today.ordinal:
                    continue
                for character, home in residents.items():
                    # An event of no known place is talked about everywhere.
                    if area is None or lives_in(home, area):
                        learn(known, character, Knowing(since, "heard"))
        result[event.id] = known
    # Later events pass on the earlier ones they tell, so a chain of tellings is followed from the latest.
    for event in reversed(events):
        told = result.get(event.reveals or "")
        if told is None:
            continue
        for character, knowing in result[event.id].items():
            if character == event.teller:
                continue
            how: How = "told" if knowing.how == "seen" else "heard"
            learn(told, character, Knowing(knowing.since, how, event.teller if how == "told" else None))
    return result


@dataclass(frozen=True)
class KnownEvent:
    event: WorldEvent
    knowing: Knowing


class CampaignNews:
    """The campaign's events and who knows them, read once for a prompt."""

    def __init__(self, project: Project, cards: CardSource, today: StoryDate) -> None:
        self.project, self.cards, self.today = project, cards, today
        self.events = campaign_events(project, cards, read_world(project, cards))
        self.residents = homes(project, cards)
        self.knowledge = knowledge(self.events, self.residents, today)

    def known_by(self, character: Slug) -> list[KnownEvent]:
        """The events the character knows, most recent first."""
        known = [
            KnownEvent(event, knowing) for event in self.events
            if (knowing := self.knowledge[event.id].get(character)) is not None
        ]
        return sorted(known, key=lambda item: item.knowing.since.position, reverse=True)

    def knowers(self, event_id: str) -> dict[Slug, Knowing]:
        return self.knowledge.get(event_id, {})

    def line(self, item: KnownEvent, language: Language) -> str:
        """The event as the character heard it: from whom, and how long ago it happened."""
        text = partial(prompt_text, language=language)
        # A rumor of the world has no date of its own.
        when = "" if item.event.origin == "world" else f", {time_ago(item.event.date or FIRST_DAY, self.today, language)}"
        if item.knowing.how == "told" and item.knowing.source:
            source = text("news.told", name=self.project.display_name(self.project.card_path(self.cards, item.knowing.source)))
        elif item.knowing.how == "heard":
            source = text("news.heard")
        else:
            source = text("news.seen")
        return f"({source}{when}) {sentence(item.event.text)}"

    def news(self, character: Slug, language: Language) -> list[str]:
        """What the character heard from others lately, the loud events first among those of the same day.

        The rumors of the locations are old talk, not news: they reach the openings and what the character has heard.
        """
        recent = [
            item for item in self.known_by(character)
            if item.knowing.how != "seen" and item.event.origin != "world"
            and self.today.ordinal - item.knowing.since.ordinal <= NEWS_DAYS
        ]
        recent.sort(key=lambda item: (item.knowing.since.ordinal, item.event.known_by == "loud"), reverse=True)
        return [self.line(item, language) for item in recent[:NEWS_LIMIT]]

    def heard_about(self, character: Slug, mentions, language: Language) -> list[str]:
        """Older things the character heard, and the rumors of the locations, that concern the scene: the people and
        places it mentions."""
        return [
            self.line(item, language) for item in self.known_by(character)
            if item.knowing.how != "seen" and mentions(item.event.text) and (
                item.event.origin == "world" or self.today.ordinal - item.knowing.since.ordinal > NEWS_DAYS
            )
        ][:HEARD_LIMIT]

    def talk_of(self, place: LocationId | None) -> list[WorldEvent]:
        """What is talked about at a place: the public events of its area, the freshest and loudest first."""
        area, region = outer_place(place), place.split("/", 1)[0] if place else None

        def freshness(event: WorldEvent) -> float:
            age = self.today.ordinal - (event.date or FIRST_DAY).ordinal
            return (2 if event.known_by == "loud" else 1) / (1 + age / 7)

        talked = [
            event for event in self.events
            if event.known_by in ("public", "loud") and (event.date or FIRST_DAY).ordinal <= self.today.ordinal
            and (event.place is None or lives_in(event.place, region if event.known_by == "loud" else area))
        ]
        return sorted(talked, key=freshness, reverse=True)[:RUMOR_LIMIT]


def scene_news(project: Project, session: Session) -> CampaignNews:
    return CampaignNews(project, session.cards, session.date or FIRST_DAY)


class KnowerView(BaseModel):
    name: str
    how: How
    # Who told it, by name.
    source: str | None = None


def knowers_router(project: Project) -> APIRouter:
    router = APIRouter(prefix="/api/campaigns/{campaign_id}/world")

    @router.get("/knowers")
    def get_knowers(campaign_id: Slug) -> dict[str, list[KnowerView]]:
        """Who knows each event of the campaign today, by event id, the witnesses first."""
        campaign = project.campaign(campaign_id)
        news = CampaignNews(project, campaign.cards, project.today(campaign))
        names = {character: project.display_name(project.card_path(campaign.cards, character)) for character in news.residents}
        order = ("seen", "told", "heard")
        return {
            event.id: [
                KnowerView(name=names.get(who, who), how=knowing.how, source=names.get(knowing.source or ""))
                for who, knowing in sorted(news.knowers(event.id).items(), key=lambda item: order.index(item[1].how))
            ]
            for event in news.events
        }

    return router
