"""What the player sees when choosing whom to play, whom to meet and where, and the order of those lists."""

from collections import Counter
from collections.abc import Callable

from fastapi import APIRouter
from pydantic import BaseModel, ValidationError

from app.campaign.portraits import Gallery, Owner, card_owner, gallery_folder, read_gallery, thumbnail_url
from app.core.models import CardSource, LibraryEntry, LocationEntry, LocationId, LocationLabel, ProjectDataError, Slug
from app.core.storage import CARD_FILE, CastKind, Entry, Project, intro, without_title
from app.i18n import AppError
from app.llm.settings_api import interface_language
from app.memories.archive import MEMORY_FILE, current_profile
from app.memories.models import MemoryArchive, ProfileVersion


class Hero(BaseModel):
    """A player character as offered when choosing whom to play in a scene of the campaign."""

    id: Slug
    name: str
    intro: str
    thumbnail: str | None
    scenes: int


class HeroSheet(Hero):
    sheet: str
    gallery: Gallery


class CastMember(Hero):
    """An NPC as offered when choosing whom to meet in a campaign."""

    memories: int


class CastSheet(CastMember, HeroSheet):
    profile: list[ProfileVersion]


class Place(LocationEntry):
    """A location as offered when choosing where a scene of the campaign takes place."""

    intro: str
    description: str
    thumbnail: str | None
    scenes: int
    ancestors: list[LocationLabel]


class PlaceSheet(Place):
    opening: str
    gallery: Gallery


class NewOrder(BaseModel):
    ids: list[Slug]


class NewLocationOrder(NewOrder):
    ids: list[LocationId]


def campaign_archive(project: Project, world: str, campaign: str, character: str) -> MemoryArchive:
    path = project.campaign_dir(world, campaign) / "characters" / character / MEMORY_FILE
    try:
        return MemoryArchive.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return MemoryArchive()
    except (ValidationError, UnicodeError) as error:
        raise ProjectDataError("error.memories.unreadable_npc", character=character) from error


def cast_router(project: Project) -> APIRouter:
    router = APIRouter()
    campaign_route = "/api/campaigns/{campaign_id}"

    def scene_counts(campaign: str, field: str) -> Counter[str]:
        return Counter(getattr(scene, field) for scene in project.summaries() if scene.campaign == campaign)

    def npc_scene_counts(campaign: str) -> Counter[str]:
        return Counter(
            character for scene in project.summaries() if scene.campaign == campaign for character in scene.characters
        )

    def hero_sheet(cards: CardSource, kind: CastKind, slug: str, name: str, scenes: Counter[str]) -> HeroSheet:
        body = without_title(project.card(cards, kind, slug, interface_language(project.settings_path)))
        owner = card_owner(project, cards, kind, slug)
        gallery = read_gallery(gallery_folder(project, owner), owner)
        return HeroSheet(
            id=slug, name=name, intro=intro(body), sheet=body, gallery=gallery, scenes=scenes[slug],
            thumbnail=thumbnail_url(owner, gallery.primary) if gallery.primary else None,
        )

    def cast_sheet(cards: CardSource, character: str, name: str, scenes: Counter[str]) -> CastSheet:
        assert cards.campaign is not None
        archive = campaign_archive(project, cards.world, cards.campaign, character)
        return CastSheet(
            **hero_sheet(cards, "characters", character, name, scenes).model_dump(), profile=current_profile(archive),
            memories=sum(entry.status == "approved" for entry in archive.entries),
        )

    def place_gallery(world: Slug, location: LocationId) -> tuple[Owner, Gallery]:
        owner = Owner(world, "locations", location)
        return owner, read_gallery(gallery_folder(project, owner), owner)

    def place(world: Slug, entry: LocationEntry, scenes: Counter[str]) -> Place:
        description = without_title(project.location_card(world, entry.id))
        owner, gallery = place_gallery(world, entry.id)
        return Place(
            **entry.model_dump(), intro=intro(description), scenes=scenes[entry.id],
            ancestors=project.location_ancestors(world, entry.id), description=description,
            thumbnail=thumbnail_url(owner, gallery.primary) if gallery.primary else None,
        )

    def ordered(save: Callable[[list[str]], list[Entry]], order: NewOrder) -> list[Entry]:
        try:
            return save(order.ids)
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error

    @router.get(campaign_route + "/characters")
    def list_cast(campaign_id: Slug) -> list[CastMember]:
        """The NPCs of the campaign; the response keeps only the fields of CastMember."""
        campaign = project.campaign(campaign_id)
        scenes = npc_scene_counts(campaign_id)
        return [
            cast_sheet(campaign.cards, entry.id, entry.name, scenes) for entry in project.campaign_cast(campaign)
        ]

    @router.get(campaign_route + "/characters/{character}")
    def show_member(campaign_id: Slug, character: Slug) -> CastSheet:
        cards = project.campaign(campaign_id).cards
        name = project.display_name(project.card_path(cards, "characters", character))
        return cast_sheet(cards, character, name, npc_scene_counts(campaign_id))

    @router.get(campaign_route + "/players")
    def list_heroes(campaign_id: Slug) -> list[Hero]:
        """The player characters of the campaign; the response keeps only the fields of Hero."""
        cards = project.campaign(campaign_id).cards
        scenes = scene_counts(campaign_id, "player")
        return [hero_sheet(cards, "players", entry.id, entry.name, scenes) for entry in project.cast(cards, "players")]

    @router.get(campaign_route + "/players/{player}")
    def show_hero(campaign_id: Slug, player: Slug) -> HeroSheet:
        cards = project.campaign(campaign_id).cards
        name = project.display_name(project.card_path(cards, "players", player))
        return hero_sheet(cards, "players", player, name, scene_counts(campaign_id, "player"))

    @router.get(campaign_route + "/locations")
    def list_places(campaign_id: Slug) -> list[Place]:
        """The locations and descriptions of the campaign's world."""
        world = project.campaign(campaign_id).world
        scenes = scene_counts(campaign_id, "location")
        return [place(world, entry, scenes) for entry in project.locations(world)]

    @router.get(campaign_route + "/locations/{location:path}")
    def show_place(campaign_id: Slug, location: LocationId) -> PlaceSheet:
        world = project.campaign(campaign_id).world
        entry = project.location_entry(world, location)
        details = place(world, entry, scene_counts(campaign_id, "location"))
        return PlaceSheet(
            **details.model_dump(), opening=project.location_opening(world, location) or "",
            gallery=place_gallery(world, location)[1],
        )

    def order_cast(world: Slug, kind: CastKind, order: NewOrder) -> list[LibraryEntry]:
        project.world_card(world)
        folder = project.cast_dir(CardSource(world), kind)
        return ordered(lambda ids: project.save_order(folder, CARD_FILE, ids), order)

    @router.put("/api/worlds/{world}/characters/order")
    def order_characters(world: Slug, order: NewOrder) -> list[LibraryEntry]:
        return order_cast(world, "characters", order)

    @router.put("/api/worlds/{world}/players/order")
    def order_players(world: Slug, order: NewOrder) -> list[LibraryEntry]:
        return order_cast(world, "players", order)

    @router.put("/api/worlds/{world}/locations/order")
    def order_locations(world: Slug, order: NewLocationOrder) -> list[LocationEntry]:
        project.world_card(world)
        return ordered(lambda ids: project.save_location_order(world, ids), order)

    return router
