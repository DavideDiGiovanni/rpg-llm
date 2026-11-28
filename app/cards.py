"""The templates of new cards and the creation of characters, locations, worlds and player characters."""

from collections.abc import Callable
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.storage import (
    WORLD_CARD,
    CardRequest,
    CastKind,
    LibraryEntry,
    LocationRequest,
    Project,
    ProjectDataError,
    Slug,
    read_text,
)

TemplateKind = Literal["personaggio", "luogo", "apertura", "mondo", "giocatore"]


class Template(BaseModel):
    markdown: str


def cards_router(project: Project) -> APIRouter:
    router = APIRouter()

    def created(create: Callable[[], LibraryEntry]) -> LibraryEntry:
        try:
            return create()
        except FileExistsError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ProjectDataError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.get("/api/templates/{kind}")
    def template(kind: TemplateKind) -> Template:
        return Template(markdown=read_text(project.config_dir / "templates" / f"{kind}.md"))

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
    def add_location(world: Slug, request: LocationRequest) -> LibraryEntry:
        return created(lambda: project.create_location(world, request))

    return router
