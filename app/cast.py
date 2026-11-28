"""What the player sees when choosing whom to play, whom to meet and where, and the order of those lists."""

import re
from collections import Counter
from collections.abc import Callable

from fastapi import APIRouter
from pydantic import BaseModel, ValidationError

from app.i18n import AppError
from app.memories import MemoryArchive, ProfileVersion, current_profile
from app.portraits import Gallery, Owner, gallery_folder, read_gallery, thumbnail_url
from app.storage import CAST, FIRST_HEADING, LOCATION_CARD, CastKind, LibraryEntry, Project, ProjectDataError, Slug, read_text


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


class Place(BaseModel):
    """A location as offered when choosing where a scene of the campaign takes place."""

    id: Slug
    name: str
    intro: str
    scenes: int


class PlaceSheet(Place):
    description: str
    opening: str


class NewOrder(BaseModel):
    ids: list[Slug]


def without_title(card: str) -> str:
    return FIRST_HEADING.sub("", card, count=1).strip()


def intro(body: str) -> str:
    """The first paragraph of a card after its title."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", body)]
    return next((block for block in blocks if block and not block.startswith("#")), "")


def campaign_archive(project: Project, world: str, campaign: str, character: str) -> MemoryArchive:
    path = project.campaign_dir(world, campaign) / CAST["characters"][0] / character / "memorie.json"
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

    def hero_sheet(world: str, kind: CastKind, slug: str, name: str, scenes: Counter[str]) -> HeroSheet:
        body = without_title(project.card(world, kind, slug))
        owner = Owner(world, kind, slug)
        gallery = read_gallery(gallery_folder(project, owner), owner)
        return HeroSheet(
            id=slug, name=name, intro=intro(body), sheet=body, gallery=gallery, scenes=scenes[slug],
            thumbnail=thumbnail_url(owner, gallery.primary) if gallery.primary else None,
        )

    def cast_sheet(world: str, campaign: str, character: str, name: str, scenes: Counter[str]) -> CastSheet:
        archive = campaign_archive(project, world, campaign, character)
        return CastSheet(
            **hero_sheet(world, "characters", character, name, scenes).model_dump(), profile=current_profile(archive),
            memories=sum(entry.status == "approved" for entry in archive.entries),
        )

    def place_sheet(world: str, location: str, name: str, scenes: Counter[str]) -> PlaceSheet:
        folder = project.location_dir(world) / location
        description = without_title(read_text(folder / LOCATION_CARD))
        opening = read_text(folder / "opening.md") if (folder / "opening.md").is_file() else ""
        return PlaceSheet(
            id=location, name=name, intro=intro(description), scenes=scenes[location],
            description=description, opening=opening,
        )

    def ordered(save: Callable[[list[str]], list[LibraryEntry]], order: NewOrder) -> list[LibraryEntry]:
        try:
            return save(order.ids)
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error

    @router.get(campaign_route + "/characters")
    def list_cast(campaign_id: Slug) -> list[CastMember]:
        """The NPCs of the campaign's world; the response keeps only the fields of CastMember."""
        world = project.campaign(campaign_id).world
        scenes = npc_scene_counts(campaign_id)
        return [
            cast_sheet(world, campaign_id, entry.id, entry.name, scenes) for entry in project.cast(world, "characters")
        ]

    @router.get(campaign_route + "/characters/{character}")
    def show_member(campaign_id: Slug, character: Slug) -> CastSheet:
        world = project.campaign(campaign_id).world
        name = project.display_name(project.card_path(world, "characters", character))
        return cast_sheet(world, campaign_id, character, name, npc_scene_counts(campaign_id))

    @router.get(campaign_route + "/players")
    def list_heroes(campaign_id: Slug) -> list[Hero]:
        """The player characters of the campaign's world; the response keeps only the fields of Hero."""
        world = project.campaign(campaign_id).world
        scenes = scene_counts(campaign_id, "player")
        return [hero_sheet(world, "players", entry.id, entry.name, scenes) for entry in project.cast(world, "players")]

    @router.get(campaign_route + "/players/{player}")
    def show_hero(campaign_id: Slug, player: Slug) -> HeroSheet:
        world = project.campaign(campaign_id).world
        name = project.display_name(project.card_path(world, "players", player))
        return hero_sheet(world, "players", player, name, scene_counts(campaign_id, "player"))

    @router.get(campaign_route + "/locations")
    def list_places(campaign_id: Slug) -> list[Place]:
        """The locations of the campaign's world; the response keeps only the fields of Place."""
        world = project.campaign(campaign_id).world
        scenes = scene_counts(campaign_id, "location")
        locations = project.entries(project.location_dir(world), LOCATION_CARD)
        return [place_sheet(world, entry.id, entry.name, scenes) for entry in locations]

    @router.get(campaign_route + "/locations/{location}")
    def show_place(campaign_id: Slug, location: Slug) -> PlaceSheet:
        world = project.campaign(campaign_id).world
        name = project.location_name(world, location)
        return place_sheet(world, location, name, scene_counts(campaign_id, "location"))

    def order_cast(world: Slug, kind: CastKind, order: NewOrder) -> list[LibraryEntry]:
        project.world_card(world)
        folder = project.cast_dir(world, kind)
        return ordered(lambda ids: project.save_order(folder, CAST[kind][1], ids), order)

    @router.put("/api/worlds/{world}/characters/order")
    def order_characters(world: Slug, order: NewOrder) -> list[LibraryEntry]:
        return order_cast(world, "characters", order)

    @router.put("/api/worlds/{world}/players/order")
    def order_players(world: Slug, order: NewOrder) -> list[LibraryEntry]:
        return order_cast(world, "players", order)

    @router.put("/api/worlds/{world}/locations/order")
    def order_locations(world: Slug, order: NewOrder) -> list[LibraryEntry]:
        project.world_card(world)
        folder = project.location_dir(world)
        return ordered(lambda ids: project.save_order(folder, LOCATION_CARD, ids), order)

    return router
