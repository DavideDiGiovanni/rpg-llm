"""Card templates and world descriptions; the World window creates and edits the cards (see app.world.editor)."""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.models import Slug
from app.core.storage import Project, read_text


TemplateKind = Literal["personaggio", "luogo", "apertura", "mondo", "giocatore"]


class Template(BaseModel):
    markdown: str


class WorldLore(BaseModel):
    markdown: str


def cards_router(project: Project) -> APIRouter:
    router = APIRouter()

    @router.get("/api/templates/{kind}")
    def template(kind: TemplateKind) -> Template:
        return Template(markdown=read_text(project.config_dir / "templates" / f"{kind}.md"))

    @router.get("/api/worlds/{world}/lore")
    def world_lore(world: Slug) -> WorldLore:
        return WorldLore(markdown=project.world_card(world))

    return router
