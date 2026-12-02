"""World descriptions; the World window creates and edits the cards (see app.world.editor)."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.models import Slug
from app.core.storage import Project


class WorldLore(BaseModel):
    markdown: str


def cards_router(project: Project) -> APIRouter:
    router = APIRouter()

    @router.get("/api/worlds/{world}/lore")
    def world_lore(world: Slug) -> WorldLore:
        return WorldLore(markdown=project.world_card(world))

    return router
