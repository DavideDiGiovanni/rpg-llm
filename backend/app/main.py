import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, HttpUrl

from app.campaign.cards import cards_router
from app.campaign.cast import cast_router
from app.campaign.checkpoints import checkpoints_router
from app.campaign.deferred import AnalysisWorker, deferred_router
from app.campaign.portraits import portraits_router
from app.campaign.routes import campaigns_router
from app.campaign.transfer import transfer_router
from app.core.legacy import migrate_card_data, migrate_player_cards, migrate_worlds
from app.core.models import Campaign, LibraryEntry, LocationEntry, WorldEntry
from app.core.storage import Project
from app.i18n import CATALOGS, DEFAULT_LANGUAGE, LANGUAGE_NAMES, AppError, translate
from app.llm.chatgpt_auth import ChatGPTAuth
from app.llm.chatgpt_provider import ChatGPT
from app.llm.ollama_catalog import list_ollama_models
from app.llm.provider import ChatProvider, GameProfile, ProviderError, Settings, create_provider, unload_used_models
from app.llm.settings_api import (
    chatgpt_local,
    chatgpt_request_scope,
    chatgpt_router,
    interface_language,
    load_settings,
    settings_bytes,
    settings_router,
)
from app.memories.now import card_history_router
from app.memories.profiles import profiles_router
from app.memories.reorganize import reorganize_router
from app.memories.rewrites import rewrites_router
from app.memories.routes import campaign_memories_router, memories_router
from app.paths import FRONTEND_DIR, REPO_ROOT
from app.scenes.routes import scenes_router
from app.world.alias_links import aliases_router
from app.world.editor import editor_router
from app.world.news import knowers_router
from app.world.npcs import npcs_router
from app.world.offscreen import offscreen_router
from app.world.people import people_router
from app.world.state import campaign_world_router, world_router


# The browser checks the page and its scripts on every load, so an update never mixes old and new files.
REVALIDATE = {"Cache-Control": "no-cache"}


class RevalidatedStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.update(REVALIDATE)
        return response


class Library(BaseModel):
    worlds: list[WorldEntry]
    campaigns: list[Campaign]
    # The characters and the locations of each campaign, by campaign id: its own copies of the world's.
    cast: dict[str, list[LibraryEntry]]
    places: dict[str, list[LocationEntry]]
    model: str
    num_ctx: int
    memory_data_collection: bool = False
    last_campaign: str | None = None


class ModelCatalogRequest(BaseModel):
    base_url: HttpUrl


class ModelCatalog(BaseModel):
    models: list[str]


def create_app(
    root: Path = REPO_ROOT,
    provider_factory: Callable[[GameProfile], ChatProvider] | None = None,
) -> FastAPI:
    project = Project(root)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # At startup, not on import: importing app.main must not touch the worlds of the repository.
        migrate_worlds(project.root)
        migrate_player_cards(project, interface_language(project.settings_path))
        migrate_card_data(project)
        for campaign in project.campaigns():
            project.copy_world(campaign)
        worker.resume()
        yield
        unload_used_models()

    app = FastAPI(title="RPG LLM", dependencies=[Depends(chatgpt_request_scope)], lifespan=lifespan)
    chatgpt_auth = ChatGPTAuth(project.root)

    def project_provider(profile: GameProfile) -> ChatProvider:
        if profile.provider == "chatgpt" and profile.model:
            if not chatgpt_local.get():
                raise ProviderError("error.chatgpt.local_only", status_code=403)
            return ChatGPT(profile, chatgpt_auth)
        return create_provider(profile, read_settings().ollama_keep_alive)

    provider_factory = provider_factory or project_provider
    app.include_router(portraits_router(project, "characters"))
    app.include_router(portraits_router(project, "characters", "campaigns"))
    app.include_router(portraits_router(project, "locations"))
    app.include_router(portraits_router(project, "locations", "campaigns"))
    app.include_router(settings_router(project, chatgpt_auth))
    app.include_router(chatgpt_router(project, chatgpt_auth))
    app.include_router(cast_router(project))
    app.include_router(people_router(project))
    app.include_router(cards_router(project))
    app.include_router(editor_router(project))

    def read_settings() -> Settings:
        return load_settings(settings_bytes(project.settings_path))

    def current_language() -> str:
        return interface_language(project.settings_path)

    app.include_router(profiles_router(project, read_settings, provider_factory))
    app.include_router(card_history_router(project))
    app.include_router(aliases_router(project, read_settings, provider_factory))
    app.include_router(rewrites_router(project, read_settings, provider_factory))
    app.include_router(reorganize_router(project, read_settings, provider_factory))
    app.include_router(world_router(project, read_settings, provider_factory))
    app.include_router(campaign_world_router(project, read_settings))
    app.include_router(knowers_router(project))
    app.include_router(memories_router(project, read_settings, provider_factory))
    app.include_router(campaign_memories_router(project, read_settings))
    app.include_router(offscreen_router(project, read_settings, provider_factory))
    app.include_router(npcs_router(project, read_settings, provider_factory))
    app.include_router(checkpoints_router(project))
    app.include_router(transfer_router(project))

    @app.exception_handler(AppError)
    async def app_error(_request: Request, error: AppError) -> JSONResponse:
        return JSONResponse(status_code=error.status_code, content={"detail": error.message(current_language())})

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError) -> JSONResponse:
        field = ".".join(str(part) for part in error.errors()[0]["loc"])
        detail = translate(current_language(), "error.request.invalid_field", field=field)
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(FileNotFoundError)
    async def missing_file(_request: Request, _error: FileNotFoundError) -> JSONResponse:
        detail = translate(current_language(), "error.storage.file_not_found")
        return JSONResponse(status_code=404, content={"detail": detail})

    @app.exception_handler(OSError)
    async def storage_failure(_request: Request, _error: OSError) -> JSONResponse:
        detail = translate(current_language(), "error.storage.access_failed")
        return JSONResponse(status_code=500, content={"detail": detail})

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(FRONTEND_DIR / "index.html", headers=REVALIDATE)

    @app.get("/i18n.js", include_in_schema=False)
    def interface_texts() -> Response:
        language = current_language()
        messages = {**CATALOGS[DEFAULT_LANGUAGE], **CATALOGS[language]}
        texts = {"language": language, "languages": LANGUAGE_NAMES, "messages": messages}
        script = f"window.I18N = {json.dumps(texts, ensure_ascii=False)};\n"
        return Response(script, media_type="text/javascript", headers={"Cache-Control": "no-store"})

    @app.get("/api/library")
    def library() -> Library:
        settings = read_settings()
        campaigns = project.campaigns()
        return Library(
            worlds=project.worlds(),
            campaigns=campaigns,
            cast={campaign.id: project.cast(campaign.cards) for campaign in campaigns},
            places={campaign.id: project.locations(campaign.cards) for campaign in campaigns},
            model=settings.game.model,
            num_ctx=settings.game.options.num_ctx,
            memory_data_collection=settings.memory_data_collection,
            last_campaign=settings.last_campaign,
        )

    @app.post("/api/settings/models")
    def installed_models(request: ModelCatalogRequest) -> ModelCatalog:
        return ModelCatalog(models=list_ollama_models(request.base_url))

    worker = AnalysisWorker(project, read_settings, provider_factory)
    app.include_router(campaigns_router(project, read_settings, provider_factory, worker))
    app.include_router(deferred_router(project, worker))
    app.include_router(scenes_router(project, read_settings, provider_factory))
    app.mount("/static", RevalidatedStaticFiles(directory=FRONTEND_DIR, check_dir=False), name="static")
    return app


app = create_app()
