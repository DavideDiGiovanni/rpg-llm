import logging
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Annotated, Callable

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, HttpUrl, StringConstraints, ValidationError, model_validator

from app.alias_links import aliases_router
from app.cards import cards_router
from app.checkpoints import CheckpointError, checkpoints_router, save_checkpoint
from app.cast import cast_router
from app.context import (
    ContextError,
    ContextUsage,
    context_usage,
    estimate_tokens,
    needs_compaction,
    prepare_turn,
    record_prompt_usage,
)
from app.memories import analyze_scene_memories, memories_router, memory_context
from app.narration import add_variant, last_turn_lock, reply_events
from app.offscreen import offscreen_router
from app.people import people_router
from app.ollama_catalog import CatalogError, list_ollama_models
from app.portraits import portraits_router
from app.profiles import profiles_router
from app.reorganize import reorganize_router
from app.rewrites import rewrites_router
from app.provider import (
    ChatMessage,
    ChatProvider,
    GameProfile,
    ProviderError,
    Settings,
    create_provider,
    generate_chat,
    stream_chat,
)
from app.settings_api import settings_router
from app.transfer import TransferError, transfer_router
from app.world import analyze_scene_world, world_context, world_router
from app.storage import (
    Campaign,
    CampaignRequest,
    CharacterNotes,
    Message,
    Project,
    ProjectDataError,
    SceneClosed,
    SceneSelection,
    Session,
    SessionSummary,
    Slug,
    StoryDate,
    StoryDateTaken,
    TimeAdvance,
    TimeSkip,
    WorldEntry,
)


# The folder with the game files: config/ and mondi/.
ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).resolve().parent / "static"
logger = logging.getLogger(__name__)

OPENING_INSTRUCTIONS = """Scrivi soltanto una breve apertura della scena in italiano. Adatta il testo base, se presente,
alla data, al momento della giornata e alle condizioni del giorno indicate nel contesto. Per il meteo, l'ora e la
stagione valgono i dati del giorno. Conserva gli altri fatti dell'apertura e quelli già stabiliti nella campagna.
Nomina il momento della giornata nella prosa, per esempio «la luce del mattino». Rendi percepibili il meteo
e la sensazione di caldo o freddo attraverso i dettagli della scena. Al chiuso usa ciò che si può osservare o sentire da lì.
Se il testo base è vuoto, descrivi brevemente il luogo e la situazione iniziale a partire dal contesto.
Lascia al giocatore la prima azione, le sue parole, i suoi pensieri e le sue decisioni."""

OPENING_PASS_INSTRUCTIONS = """Il giocatore ha ceduto il primo turno fuori gioco. Riparti dall'ultimo istante narrato
e conserva l'ora e le condizioni atmosferiche indicate nel contesto.
Fai comparire nella prosa almeno un dettaglio concreto dell'aspetto o degli abiti del personaggio giocante, usando solo
i tratti osservabili della sua scheda. Cita gli oggetti senza specificare come li porta o li usa.
Aggiungi un fatto nuovo e concreto attraverso il gesto di un PNG, una sua battuta o un cambiamento nell'ambiente.
Se un PNG è già in attesa di una risposta, fai accadere qualcosa mentre aspetta. Lascia al giocatore le azioni
volontarie, anche un cenno, oltre a battute, intenzioni, pensieri ed emozioni del suo personaggio."""


class Library(BaseModel):
    worlds: list[WorldEntry]
    campaigns: list[Campaign]
    model: str
    num_ctx: int


MessageCount = Annotated[int, Field(ge=0, strict=True)]
TurnText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PlayerTurn(BaseModel):
    content: TurnText | None = None
    expected_message_count: MessageCount | None = None
    pass_turn: bool = False

    @model_validator(mode="after")
    def check_turn(self) -> "PlayerTurn":
        if self.pass_turn == (self.content is not None):
            raise ValueError("Scrivi un turno oppure cedilo al narratore.")
        return self


class Regeneration(BaseModel):
    expected_message_count: MessageCount
    # A corrected text of the player's last message, when the player edits it before regenerating.
    content: TurnText | None = None


class VariantChoice(BaseModel):
    expected_message_count: MessageCount
    index: Annotated[int, Field(ge=0, strict=True)]


class ReplyEdit(BaseModel):
    expected_message_count: MessageCount
    content: TurnText


class LastTurn(BaseModel):
    editable: bool
    reason: str | None = None


class SceneTime(BaseModel):
    """A scene and its campaign after story time has passed."""

    session: Session
    campaign: Campaign


class OffscreenSetting(BaseModel):
    enabled: bool


class ModelCatalogRequest(BaseModel):
    base_url: HttpUrl


class ModelCatalog(BaseModel):
    models: list[str]


def create_app(
    root: Path = ROOT,
    provider_factory: Callable[[GameProfile], ChatProvider] = create_provider,
) -> FastAPI:
    app = FastAPI(title="RPG LLM")
    project = Project(root)
    app.include_router(portraits_router(project, "characters"))
    app.include_router(portraits_router(project, "players"))
    app.include_router(settings_router(project))
    app.include_router(cast_router(project))
    app.include_router(people_router(project))
    app.include_router(cards_router(project))
    turns_lock = Lock()
    active_turns: set[str] = set()
    # Scenes whose reply the player asked to stop: the text written so far becomes the reply.
    stop_requests: set[str] = set()

    def claim_turn(session_id: Slug, busy: str) -> None:
        with turns_lock:
            if session_id in active_turns:
                raise HTTPException(status_code=409, detail=busy)
            active_turns.add(session_id)
            stop_requests.discard(session_id)

    def release_turn(session_id: Slug) -> None:
        with turns_lock:
            active_turns.discard(session_id)
            stop_requests.discard(session_id)

    @contextmanager
    def scene_turn(session_id: Slug, busy: str) -> Iterator[None]:
        """Let one change at a time touch the scene transcript."""
        claim_turn(session_id, busy)
        try:
            yield
        finally:
            release_turn(session_id)

    def campaign_change(campaign_id: Slug) -> AbstractContextManager[None]:
        return scene_turn(f"campaign:{campaign_id}", "È in corso un'altra operazione per questa campagna.")

    def read_settings() -> Settings:
        try:
            return Settings.read(project.settings_path)
        except FileNotFoundError as error:
            raise HTTPException(status_code=500, detail="Il file settings.json è assente.") from error
        except ValidationError as error:
            issue = error.errors()[0]
            field = ".".join(str(part) for part in issue["loc"]) or "JSON"
            detail = f"Configurazione settings.json non valida in {field}. {issue['msg']}"
            raise HTTPException(status_code=500, detail=detail) from error

    def recorded_state(session: Session, settings: Settings) -> str:
        """What the narrator receives from the campaign: the world state and the NPC's memories."""
        sections = []
        budget = min(1024, settings.game.options.num_ctx // 10)
        for name, build in (("world state", world_context), ("memories", memory_context)):
            try:
                sections.append(build(project, session, budget))
            except (ProjectDataError, OSError) as error:
                logger.warning("Could not load %s for scene %s. %s", name, session.id, error)
        return "\n\n".join(section for section in sections if section)

    def scene_prompt(session: Session, recorded: str) -> str:
        return "\n\n".join(part for part in (project.prompt(session), recorded) if part)

    def adapt_opening(session: Session, opening: str) -> str:
        settings = read_settings()
        system = scene_prompt(session, recorded_state(session, settings))
        messages: list[ChatMessage] = [
            {"role": "system", "content": f"{system}\n\n# Compito per l'apertura\n{OPENING_INSTRUCTIONS}"},
            {"role": "user", "content": f"# Testo base del luogo\n\n{opening}"},
        ]
        if estimate_tokens(messages) > settings.game.options.num_ctx - settings.game.options.num_predict:
            raise ContextError("Il contesto di Gioco è troppo piccolo per preparare l'apertura della scena.")
        result = generate_chat(provider_factory(settings.game), messages)
        if result.done_reason == "length":
            raise ProviderError("L'apertura della scena è stata troncata. Aumenta il limite di generazione.")
        if not result.content.strip():
            raise ProviderError("Il narratore ha restituito un'apertura vuota. Riprova a iniziare la scena.")
        return result.content.strip()

    def consolidate_scene(session_id: Slug, settings: Settings) -> None:
        """Propose memories and world changes for the turns about to be summarized.

        A failure leaves those turns to the summary, so the turn goes on.
        """
        for name, analyze in (("memories", analyze_scene_memories), ("world state", analyze_scene_world)):
            try:
                analyze(project, session_id, settings.memory, provider_factory)
            except HTTPException as error:
                logger.warning("Could not update %s before compacting scene %s. %s", name, session_id, error.detail)
            except (ProviderError, ProjectDataError, OSError) as error:
                logger.warning("Could not update %s before compacting scene %s. %s", name, session_id, error)

    app.include_router(profiles_router(project, read_settings, provider_factory))
    app.include_router(aliases_router(project, read_settings, provider_factory))
    app.include_router(rewrites_router(project, read_settings, provider_factory))
    app.include_router(reorganize_router(project, read_settings, provider_factory))
    app.include_router(world_router(project, read_settings, provider_factory))
    app.include_router(memories_router(project, read_settings, provider_factory))
    app.include_router(offscreen_router(project, read_settings, provider_factory))
    app.include_router(checkpoints_router(project, scene_turn))
    app.include_router(transfer_router(project, scene_turn, campaign_change))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError) -> JSONResponse:
        field = ".".join(str(part) for part in error.errors()[0]["loc"])
        return JSONResponse(status_code=422, content={"detail": f"Dati non validi nel campo {field}."})

    @app.exception_handler(FileNotFoundError)
    async def missing_file(_request: Request, error: FileNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(error)})

    @app.exception_handler(ProjectDataError)
    async def invalid_project_data(_request: Request, error: ProjectDataError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": str(error)})

    @app.exception_handler(OSError)
    async def storage_failure(_request: Request, _error: OSError) -> JSONResponse:
        return JSONResponse(status_code=500, content={"detail": "Impossibile accedere ai file del progetto."})

    @app.exception_handler(StoryDateTaken)
    async def story_date_taken(_request: Request, error: StoryDateTaken) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(error)})

    @app.exception_handler(CheckpointError)
    async def checkpoint_failure(_request: Request, error: CheckpointError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(error)})

    @app.exception_handler(TransferError)
    async def transfer_failure(_request: Request, error: TransferError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(error)})

    @app.exception_handler(ProviderError)
    async def provider_failure(_request: Request, error: ProviderError) -> JSONResponse:
        return JSONResponse(status_code=502, content={"detail": str(error)})

    @app.exception_handler(ContextError)
    async def context_failure(_request: Request, error: ContextError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(error)})

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/library")
    def library() -> Library:
        game = read_settings().game
        return Library(
            worlds=project.worlds(),
            campaigns=project.campaigns(),
            model=game.model,
            num_ctx=game.options.num_ctx,
        )

    @app.post("/api/settings/models")
    def installed_models(request: ModelCatalogRequest) -> ModelCatalog:
        try:
            return ModelCatalog(models=list_ollama_models(request.base_url))
        except CatalogError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    @app.put("/api/campaigns/{campaign_id}/date")
    def set_campaign_date(campaign_id: Slug, date: StoryDate) -> Campaign:
        with campaign_change(campaign_id):
            campaign = project.campaign(campaign_id)
            campaign.date = date
            project.save_campaign(campaign)
            return campaign

    @app.put("/api/campaigns/{campaign_id}/offscreen")
    def set_campaign_offscreen(campaign_id: Slug, setting: OffscreenSetting) -> Campaign:
        with campaign_change(campaign_id):
            campaign = project.campaign(campaign_id)
            campaign.offscreen = setting.enabled
            project.save_campaign(campaign)
            return campaign

    def move_time(session_id: Slug, change: Callable[[], tuple[Session, Campaign]]) -> SceneTime:
        campaign_id = project.read(session_id).campaign
        with campaign_change(campaign_id), scene_turn(session_id, "Questa sessione ha un turno in corso."):
            try:
                session, campaign = change()
            except SceneClosed as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            return SceneTime(session=session, campaign=campaign)

    @app.post("/api/sessions/{session_id}/end")
    def end_scene(session_id: Slug, advance: TimeAdvance) -> SceneTime:
        def checkpoint() -> None:
            save_checkpoint(project, session_id, "auto", "Fine scena")

        return move_time(session_id, lambda: project.end_scene(session_id, advance, checkpoint))

    @app.post("/api/sessions/{session_id}/time")
    def pass_time(session_id: Slug, skip: TimeSkip) -> SceneTime:
        def change() -> tuple[Session, Campaign]:
            moved = project.pass_time(session_id, skip)
            save_checkpoint(project, session_id, "auto", "Passa il tempo")
            return moved

        return move_time(session_id, change)

    @app.post("/api/campaigns", status_code=status.HTTP_201_CREATED)
    def start_campaign(request: CampaignRequest) -> Campaign:
        return project.create_campaign(request)

    @app.get("/api/sessions")
    def sessions() -> list[SessionSummary]:
        return project.summaries()

    @app.post("/api/sessions", status_code=status.HTTP_201_CREATED)
    def start_session(selection: SceneSelection) -> Session:
        with campaign_change(selection.campaign):
            session = project.create(selection, adapt_opening)
            save_checkpoint(project, session.id, "auto", "Inizio scena")
            return session

    @app.get("/api/sessions/{session_id}")
    def session_info(session_id: Slug) -> Session:
        return project.read(session_id)

    @app.get("/api/sessions/{session_id}/character")
    def session_character_notes(session_id: Slug) -> CharacterNotes:
        return project.character_notes(project.read(session_id))

    @app.get("/api/sessions/{session_id}/context")
    def session_context(session_id: Slug) -> ContextUsage:
        session = project.read(session_id)
        settings = read_settings()
        return context_usage(scene_prompt(session, recorded_state(session, settings)), session, settings)

    def open_session(session_id: Slug, expected: int | None) -> Session:
        session = project.read(session_id)
        if session.closed:
            raise HTTPException(status_code=409, detail="La scena è chiusa: aprine una nuova per continuare.")
        if expected is not None and expected != len(session.messages):
            raise HTTPException(status_code=409, detail="La sessione è cambiata. Riaprila e riprova.")
        return session

    def editable_session(session_id: Slug, expected: int) -> Session:
        session = open_session(session_id, expected)
        reason = last_turn_lock(project, session)
        if reason:
            raise HTTPException(status_code=409, detail=reason)
        return session

    def narrate(session_id: Slug, session: Session, history: Session, turn: Message,
                finish: Callable[[Session, str], None]) -> StreamingResponse:
        """Stream the reply to the turn after history, then let finish write it into the scene and save it.

        The scene stays claimed until the reply ends; an error before the reply releases it at once.
        """
        try:
            settings = read_settings()
            recorded = recorded_state(history, settings)
            system = scene_prompt(history, recorded)
            if turn.opening_pass:
                system += f"\n\n# Il giocatore ha ceduto il turno\n{OPENING_PASS_INSTRUCTIONS}"
            if needs_compaction(system, history, turn.content, settings):
                consolidate_scene(session_id, settings)
            prepared = prepare_turn(system, history, turn.content, settings, provider_factory, recorded)
            pieces = stream_chat(provider_factory(settings.game), prepared.messages)
        except BaseException:
            release_turn(session_id)
            raise

        def save(text: str, prompt_tokens: int | None) -> Session:
            finish(session, text)
            session.compaction = prepared.compaction
            record_prompt_usage(session, prepared, settings, prompt_tokens)
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

        def lines() -> Iterator[str]:
            try:
                yield from reply_events(pieces, lambda: session_id in stop_requests, save)
            finally:
                release_turn(session_id)

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.post("/api/sessions/{session_id}/turn")
    def play_turn(session_id: Slug, turn: PlayerTurn) -> StreamingResponse:
        claim_turn(session_id, "Questa sessione ha già un turno in corso.")
        try:
            session = open_session(session_id, turn.expected_message_count)
            if turn.pass_turn and not session.can_pass_opening():
                raise HTTPException(status_code=409, detail="Puoi cedere il primo turno dopo l'apertura della scena.")
        except BaseException:
            release_turn(session_id)
            raise

        message = Message(role="user", content=turn.content or "Turno ceduto al narratore.", opening_pass=turn.pass_turn)

        def finish(scene: Session, text: str) -> None:
            if scene.messages:
                scene.messages[-1].variants = []
            scene.messages.extend((message, Message(role="assistant", content=text)))

        return narrate(session_id, session, session, message, finish)

    @app.post("/api/sessions/{session_id}/regenerate")
    def regenerate(session_id: Slug, request: Regeneration) -> StreamingResponse:
        claim_turn(session_id, "Questa sessione ha già un turno in corso.")
        try:
            session = editable_session(session_id, request.expected_message_count)
        except BaseException:
            release_turn(session_id)
            raise
        message = session.messages[-2]
        if request.content is not None:
            message = message.model_copy(update={"content": request.content, "opening_pass": False})
        history = session.model_copy(update={"messages": session.messages[:-2]})

        def finish(scene: Session, text: str) -> None:
            reply = scene.messages[-1]
            if scene.messages[-2].opening_pass != message.opening_pass:
                reply.content = text
                reply.variants = []
            else:
                add_variant(reply, text)
            scene.messages[-2] = message

        return narrate(session_id, session, history, message, finish)

    @app.post("/api/sessions/{session_id}/stop", status_code=status.HTTP_204_NO_CONTENT)
    def stop_reply(session_id: Slug) -> None:
        with turns_lock:
            if session_id in active_turns:
                stop_requests.add(session_id)

    @app.get("/api/sessions/{session_id}/last-turn")
    def last_turn(session_id: Slug) -> LastTurn:
        reason = last_turn_lock(project, project.read(session_id))
        return LastTurn(editable=reason is None, reason=reason)

    @app.put("/api/sessions/{session_id}/variant")
    def choose_variant(session_id: Slug, choice: VariantChoice) -> Session:
        with scene_turn(session_id, "Questa sessione ha un turno in corso."):
            session = editable_session(session_id, choice.expected_message_count)
            reply = session.messages[-1]
            if choice.index >= len(reply.variants):
                raise HTTPException(status_code=404, detail="Versione della risposta non trovata.")
            reply.content = reply.variants[choice.index]
            project.save(session)
            return session

    @app.put("/api/sessions/{session_id}/reply")
    def edit_reply(session_id: Slug, edit: ReplyEdit) -> Session:
        with scene_turn(session_id, "Questa sessione ha un turno in corso."):
            session = editable_session(session_id, edit.expected_message_count)
            reply = session.messages[-1]
            if reply.variants:
                reply.variants[reply.variants.index(reply.content)] = edit.content
            reply.content = edit.content
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    app.mount("/static", StaticFiles(directory=STATIC, check_dir=False), name="static")
    return app


app = create_app()
