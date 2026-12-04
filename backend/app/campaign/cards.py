"""The setting of a campaign; the World window creates and edits the cards (see app.world.editor)."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.models import Slug
from app.core.storage import Project


class WorldLore(BaseModel):
    markdown: str


def cards_router(project: Project) -> APIRouter:
    router = APIRouter()

    @router.get("/api/campaigns/{campaign_id}/lore")
    def campaign_lore(campaign_id: Slug) -> WorldLore:
        """The campaign's own copy of its world's setting."""
        return WorldLore(markdown=project.world_card(project.campaign(campaign_id).cards))

    return router
