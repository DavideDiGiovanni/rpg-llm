"""Card templates, world descriptions and creation of world content."""

from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, status
from pydantic import BaseModel

from app.core.models import (
    CardRequest,
    LibraryEntry,
    LocationEntry,
    LocationFolder,
    LocationRequest,
    ProjectDataError,
    Slug,
)
from app.core.storage import WORLD_CARD, CastKind, Entry, Project, read_text
from app.i18n import AppError


TemplateKind = Literal["personaggio", "luogo", "apertura", "mondo", "giocatore"]


class Template(BaseModel):
    markdown: str


class WorldLore(BaseModel):
    markdown: str


def cards_router(project: Project) -> APIRouter:
    router = APIRouter()

    def created(create: Callable[[], Entry]) -> Entry:
        try:
            return create()
        except ProjectDataError as error:
            raise AppError(error.key, status_code=422, **error.params) from error

    @router.get("/api/templates/{kind}")
    def template(kind: TemplateKind) -> Template:
        return Template(markdown=read_text(project.config_dir / "templates" / f"{kind}.md"))

    @router.get("/api/worlds/{world}/lore")
    def world_lore(world: Slug) -> WorldLore:
        return WorldLore(markdown=project.world_card(world))

    @router.get("/api/worlds/{world}/location-folders")
    def location_folders(world: Slug) -> list[LocationFolder]:
        return project.location_folders(world)

    @router.post("/api/worlds", status_code=status.HTTP_201_CREATED)
    def add_world(request: CardRequest) -> LibraryEntry:
        return created(lambda: project.create_card(project.worlds_dir, WORLD_CARD, request.markdown))

    def add_person(world: Slug, kind: CastKind, request: CardRequest) -> LibraryEntry:
        return created(lambda: project.create_cast_card(world, kind, request.markdown))

    @router.post("/api/worlds/{world}/characters", status_code=status.HTTP_201_CREATED)
    def add_character(world: Slug, request: CardRequest) -> LibraryEntry:
        return add_person(world, "characters", request)

    @router.post("/api/worlds/{world}/players", status_code=status.HTTP_201_CREATED)
    def add_player(world: Slug, request: CardRequest) -> LibraryEntry:
        return add_person(world, "players", request)

    @router.post("/api/worlds/{world}/locations", status_code=status.HTTP_201_CREATED)
    def add_location(world: Slug, request: LocationRequest) -> LocationEntry:
        return created(lambda: project.create_location(world, request))

    return router
