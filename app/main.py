import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from shutil import rmtree
from typing import Annotated, Any, Callable

from fastapi import Depends, FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, StringConstraints, model_validator

from app.alias_links import aliases_router
from app.cards import cards_router
from app.checkpoints import checkpoints_dir, checkpoints_router, save_checkpoint
from app.cast import cast_router
from app.chatgpt_auth import ChatGPTAuth
from app.chatgpt_provider import ChatGPT
from app.context import (
    ContextError,
    ContextUsage,
    OUT_OF_GAME_TAG,
    context_usage,
    estimate_tokens,
    model_content,
    needs_compaction,
    prepare_turn,
    record_prompt_usage,
)
from app.i18n import CATALOGS, DEFAULT_LANGUAGE, LANGUAGE_NAMES, AppError, translate
from app.memories import (
    ARCHIVE_LOCK, analyze_scene_memories, memories_router, memory_context, memory_dir, read_memories,
    record_analysis, scene_character,
)
from app.narration import add_variant, last_turn_lock, reply_events
from app.npcs import npcs_router
from app.offscreen import NOTE_LIMIT, OffscreenAction, OffscreenPlan, action_actors, apply_offscreen, offscreen_router
from app.people import people_router
from app.ollama_catalog import list_ollama_models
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
from app.scene_removal import trash_open_scene
from app.settings_api import (
    chatgpt_local, chatgpt_request_scope, chatgpt_router, interface_language, load_settings, settings_bytes, settings_router,
)
from app.transfer import transfer_router
from app.world import WORLD_LOCK, analyze_scene_world, world_context, world_router
from app.storage import (
    CAMPAIGN_FILE,
    Campaign,
    CampaignRequest,
    CharacterNotes,
    Message,
    MessageIndex,
    Project,
    ProjectDataError,
    SceneSelection,
    SceneClosed,
    Session,
    SessionSummary,
    Slug,
    StoryDate,
    TimeAdvance,
    TimeSkip,
    WorldEntry,
    write_atomically,
)
from app.tasks import CLAIMS, Claim, whole_campaign


# The folder with the game files: config/ and mondi/.
ROOT = Path(__file__).resolve().parents[1]
STATIC = Path(__file__).resolve().parent / "static"
# The browser checks the page and its scripts on every load, so an update never mixes old and new files.
REVALIDATE = {"Cache-Control": "no-cache"}


class RevalidatedStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers.update(REVALIDATE)
        return response
logger = logging.getLogger(__name__)

OPENING_INSTRUCTIONS = """Scrivi soltanto una breve apertura della scena. Adatta il testo base, se presente,
alla data, al momento della giornata e alle condizioni del giorno indicate nel contesto. Per il meteo, l'ora e la
stagione valgono i dati del giorno. Conserva gli altri fatti dell'apertura e quelli già stabiliti nella campagna.
Ambienta l'apertura nel luogo scelto per questa scena, indicato nella richiesta. Se lo stato del mondo,
gli eventi o i ricordi collocano altrove il personaggio del giocatore o un PNG della scena, quella posizione
vale per ciò che è successo prima dell'apertura. Descrivi il luogo scelto e ciò che si può osservare da lì.
Nomina il momento della giornata nella prosa, per esempio «la luce del mattino». Rendi percepibili il meteo
e la sensazione di caldo o freddo attraverso i dettagli della scena. Al chiuso usa ciò che si può osservare o sentire da lì.
Se il testo base è vuoto, descrivi brevemente il luogo e la situazione iniziale a partire dal contesto.
Lascia al giocatore la prima azione, le sue parole, i suoi pensieri e le sue decisioni.
Qui sei tu a scrivere l'apertura: la regola che la tratta come già avvenuta vale per i turni successivi."""

PASS_TURN_INSTRUCTIONS = """Il giocatore passa il turno fuori gioco: il suo personaggio resta in scena senza intervenire.
Riparti dall'ultimo istante narrato e fai proseguire la scena per un breve tratto. I PNG presenti parlano, agiscono
e reagiscono tra loro o verso il personaggio del giocatore secondo i loro obiettivi e ciò che sanno. Se non ci sono PNG,
fai andare avanti il mondo con un evento o un cambiamento coerente con la situazione. Il personaggio del giocatore
non parla, non agisce e non ha pensieri o reazioni narrate. Chiudi in un punto naturale in cui il giocatore può intervenire."""

OUT_OF_GAME_INSTRUCTIONS = f"""Il giocatore ti scrive fuori gioco, come persona e non come il suo personaggio: una domanda,
un chiarimento o un'osservazione sul racconto. I messaggi segnati con {OUT_OF_GAME_TAG} sono scambi fuori gioco.
Rispondi come un master che parla al tavolo con il giocatore. Per questa risposta non valgono le regole di stile
della narrazione: scrivi testo semplice, senza corsivo, senza virgolette di dialogo e senza descrizioni d'atmosfera,
in una o due frasi dirette. Non far avanzare la scena: i PNG, il mondo e il personaggio del giocatore restano fermi.
Se il giocatore segnala un errore, riconoscilo e tienine conto nei turni successivi. Rivela lo stato nascosto solo se
il giocatore lo chiede esplicitamente. Per data, momento della giornata e meteo usa i dati della scena.
Dopo la risposta fermati: niente narrazione. Esempio: alla domanda «Quanto dista il villaggio?» rispondi
«Circa mezza giornata a piedi lungo la strada principale.»"""

OUT_OF_GAME_REMINDER = (
    "(Rispondi fuori gioco, come il master al tavolo: testo semplice, senza corsivo, una o due frasi, poi fermati.)"
)

def out_of_game_answer(text: str) -> str:
    """The first paragraph of the narrator's out-of-game answer.

    The answer is one or two sentences: a small model sometimes appends narration or repeats its instructions after it.
    """
    first = re.split(r"\n\s*\n", text.removeprefix(OUT_OF_GAME_TAG).strip(), maxsplit=1)[0].strip()
    return text if first.startswith("*") else first


CHARACTER_ENTRANCE_INSTRUCTIONS = """Fai entrare in scena adesso {names}. Riparti dall'ultimo istante narrato
e dai fatti già stabiliti. Mostra l'ingresso con un dettaglio osservabile, un gesto o una battuta adatta alla situazione.{together}
Chi entra è stato assente fino a questo momento. Rispetta ciò che sanno i nuovi arrivati e chi è già in scena.
La richiesta è fuori gioco. Lascia al giocatore le azioni, le parole, le intenzioni e le reazioni del suo personaggio."""

ENTRANCE_AFTER_PLAYER_INSTRUCTIONS = """Rispondi prima all'azione del giocatore nel suo ultimo messaggio. Poi, nella stessa risposta,
fai entrare in scena {names}. Mostra l'ingresso con un dettaglio osservabile, un gesto o una battuta adatta alla situazione.{together}
Chi entra era assente durante l'azione del giocatore. Rispetta ciò che sanno i nuovi arrivati e chi è già in scena.
Lascia al giocatore le azioni, le parole, le intenzioni e le reazioni del suo personaggio."""

CHARACTER_EXIT_INSTRUCTIONS = """Fai uscire di scena adesso {names}. Riparti dall'ultimo istante narrato
e dai fatti già stabiliti. Mostra come se ne va con un gesto, una battuta di congedo o un motivo plausibile nella situazione.
Dopo questa risposta {names} non è più presente: chi resta in scena non gli si rivolge più come se fosse lì.
La richiesta è fuori gioco. Lascia al giocatore le azioni, le parole, le intenzioni e le reazioni del suo personaggio."""

GROUP_INSTRUCTIONS = """ Presentali insieme, nello stesso momento e nella stessa situazione, in modo coerente
con i loro ruoli e rapporti, senza farli arrivare uno dopo l'altro."""


def group_text(template: str, names: list[str]) -> str:
    joined = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} e {names[-1]}"
    return template.format(names=joined, together=GROUP_INSTRUCTIONS if len(names) > 1 else "")


class Library(BaseModel):
    worlds: list[WorldEntry]
    campaigns: list[Campaign]
    model: str
    num_ctx: int
    memory_data_collection: bool = False


MessageCount = MessageIndex
TurnText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PlayerTurn(BaseModel):
    # The player's words, or the optional direction of a passed turn.
    content: TurnText | None = None
    expected_message_count: MessageCount | None = None
    pass_turn: bool = False
    out_of_game: bool = False
    character_intros: list[Slug] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_turn(self) -> "PlayerTurn":
        if not self.pass_turn and self.content is None:
            raise ValueError("Scrivi un turno oppure cedilo al narratore.")
        if self.pass_turn and self.out_of_game:
            raise ValueError("Un turno passato non può essere fuori gioco.")
        if self.character_intros and (self.pass_turn or self.out_of_game):
            raise ValueError("Per far entrare un PNG dopo la tua azione, invia un turno di gioco.")
        if len(set(self.character_intros)) != len(self.character_intros):
            raise ValueError("Ogni PNG può comparire una sola volta.")
        return self


class SceneExit(BaseModel):
    # The narrator message in which the NPC left, the last one they live; without it the narrator narrates the exit.
    message: MessageIndex | None = None
    expected_message_count: MessageCount


class Regeneration(BaseModel):
    expected_message_count: MessageCount
    # A corrected text of the player's last message, when the player edits it before regenerating.
    content: TurnText | None = None
    # The player's direction for the new version.
    direction: TurnText | None = None


class SceneCharacters(BaseModel):
    characters: Annotated[list[Slug], Field(min_length=1)]
    expected_message_count: MessageCount
    # The message from which the NPCs were already present; without it they enter now.
    start: MessageIndex | None = None
    expected_start_content: str | None = None

    @model_validator(mode="after")
    def check_characters(self) -> "SceneCharacters":
        if len(set(self.characters)) != len(self.characters):
            raise ValueError("Ogni PNG può comparire una sola volta.")
        return self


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
    next_session: Session | None = None


class CampaignTime(TimeAdvance):
    since: StoryDate | None = None


class TimeProgress(TimeSkip):
    since: StoryDate | None = None
    expected_updated_at: AwareDatetime | None = None
    azioni: Annotated[list[OffscreenAction], Field(max_length=NOTE_LIMIT)] = Field(default_factory=list)


class EndSceneProgress(TimeProgress):
    next_scene: SceneSelection | None = None


class OffscreenSetting(BaseModel):
    enabled: bool


class ModelCatalogRequest(BaseModel):
    base_url: HttpUrl


class ModelCatalog(BaseModel):
    models: list[str]


def time_files(project: Project, session: Session, actions: list[OffscreenAction]) -> list[Path]:
    folder = project.campaign_dir(session.world, session.campaign)
    paths = [project.scene_path(session), folder / CAMPAIGN_FILE]
    if actions:
        paths.extend(folder / filename for filename in ("stato.json", "stato.md"))
        actors = action_actors(project, session)
        affected = {actors[action.chi.casefold()] for action in actions if action.chi.casefold() in actors}
        for character in sorted(affected):
            memory = memory_dir(project, session, character)
            paths.extend(memory / filename for filename in ("memorie.json", "memorie.md"))
    return paths


@contextmanager
def time_writes(project: Project, files: list[Path]) -> Iterator[list[Path]]:
    """Restore the touched files when any part of a time change fails."""
    previous: dict[Path, bytes | None] = {}
    for path in files:
        try:
            previous[path] = path.read_bytes()
        except FileNotFoundError:
            previous[path] = None
    checkpoints: list[Path] = []
    try:
        yield checkpoints
    except Exception:
        for path, original in previous.items():
            try:
                if original is None:
                    path.unlink(missing_ok=True)
                elif not path.exists() or path.read_bytes() != original:
                    write_atomically(project.root, path, original)
            except OSError:
                logger.exception("Could not restore %s after a failed time change", path)
        for folder in checkpoints:
            try:
                rmtree(folder)
            except OSError:
                logger.exception("Could not remove the autosave %s after a failed time change", folder)
        raise


def create_app(
    root: Path = ROOT,
    provider_factory: Callable[[GameProfile], ChatProvider] | None = None,
) -> FastAPI:
    app = FastAPI(title="RPG LLM", dependencies=[Depends(chatgpt_request_scope)])
    project = Project(root)
    chatgpt_auth = ChatGPTAuth(project.root)

    def project_provider(profile: GameProfile) -> ChatProvider:
        if profile.provider == "chatgpt" and profile.model:
            if not chatgpt_local.get():
                raise ProviderError("error.chatgpt.local_only", status_code=403)
            return ChatGPT(profile, chatgpt_auth)
        return create_provider(profile)

    provider_factory = provider_factory or project_provider
    app.include_router(portraits_router(project, "characters"))
    app.include_router(portraits_router(project, "players"))
    app.include_router(settings_router(project, chatgpt_auth))
    app.include_router(chatgpt_router(project, chatgpt_auth))
    app.include_router(cast_router(project))
    app.include_router(people_router(project))
    app.include_router(cards_router(project))
    # Scenes whose reply the player asked to stop: the text written so far becomes the reply.
    stop_requests: set[str] = set()

    def scene_turn(session_id: Slug) -> Claim:
        """Let one change at a time touch the scene transcript."""
        claim = CLAIMS.claim(("scene", session_id), project.read(session_id).campaign, "error.scene.busy")
        stop_requests.discard(session_id)
        return claim

    def end_turn(claim: Claim, session_id: Slug) -> None:
        stop_requests.discard(session_id)
        claim.release()

    def campaign_change(campaign_id: Slug) -> Claim:
        return CLAIMS.claim(("campaign", campaign_id), campaign_id, "error.campaign.busy")

    def read_settings() -> Settings:
        return load_settings(settings_bytes(project.settings_path))

    def current_language() -> str:
        return interface_language(project.settings_path)

    def recorded_state(session: Session, settings: Settings) -> str:
        """What the narrator receives from the campaign: the world state and the NPCs' memories."""
        sections = []
        budget = min(1024, settings.game.options.num_ctx // 10)
        for name, build in (("world state", world_context), ("memories", memory_context)):
            try:
                sections.append(build(project, session, budget))
            except (ProjectDataError, OSError) as error:
                logger.warning("Could not load %s for scene %s. %s", name, session.id, error)
        return "\n\n".join(section for section in sections if section)

    def scene_prompt(
        session: Session, recorded: str, settings: Settings, *,
        entering: list[Slug] | None = None, leaving: list[Slug] | None = None,
    ) -> str:
        scene = project.prompt(session, settings.language, entering=entering or (), leaving=leaving or ())
        return "\n\n".join(part for part in (scene, recorded) if part)

    def adapt_opening(session: Session, opening: str, actions: list[OffscreenAction] | None = None) -> str:
        settings = read_settings()
        system = scene_prompt(session, recorded_state(session, settings), settings)
        location = " › ".join(project.scene_location_names(session))
        if actions:
            changes = json.dumps([action.model_dump() for action in actions], ensure_ascii=False)
            system += (
                "\n\n# Azioni confermate prima dell'apertura\n"
                "Sono già avvenute. Le loro conseguenze aggiornano lo stato precedente. "
                "Rispetta chi ne è a conoscenza.\n" + changes
            )
        messages: list[ChatMessage] = [
            {"role": "system", "content": f"{system}\n\n# Compito per l'apertura\n{OPENING_INSTRUCTIONS}"},
            {"role": "user", "content": f"# Luogo scelto per questa apertura\n{location}\n\n# Testo base del luogo\n\n{opening}"},
        ]
        if estimate_tokens(messages) > settings.game.options.num_ctx - settings.game.options.num_predict:
            raise ContextError("error.opening.context_too_small")
        result = generate_chat(provider_factory(settings.game), messages)
        if result.done_reason == "length":
            raise ProviderError("error.opening.truncated")
        if not result.content.strip():
            raise ProviderError("error.opening.empty")
        return result.content.strip()

    def record_summary(session_id: Slug, record: dict[str, Any]) -> None:
        """Keep a compaction summary of the Memory profile among the training data."""
        record_analysis(project, {
            "time": datetime.now(UTC).isoformat(timespec="seconds"), "session": session_id, **record,
        }, collecting=True)

    def consolidate_scene(session_id: Slug, settings: Settings, message_limit: int) -> None:
        """Propose memories and world changes for the turns about to be summarized.

        During regeneration, message_limit excludes the reply being replaced.
        A failure leaves those turns to the summary, so the turn goes on.
        """
        analysis = [
            (f"memories of {character}", partial(
                analyze_scene_memories, language=settings.language, character=character,
                collecting=settings.memory_data_collection, voice=settings.memory_voice,
            ))
            for character in project.read(session_id).characters
        ]
        analysis.append(("world state", partial(
            analyze_scene_world, language=settings.language, collecting=settings.memory_data_collection,
        )))
        for name, analyze in analysis:
            try:
                analyze(project, session_id, settings.memory, provider_factory, message_limit=message_limit)
            except (AppError, OSError) as error:
                logger.warning("Could not update %s before compacting scene %s. %s", name, session_id, error)

    app.include_router(profiles_router(project, read_settings, provider_factory))
    app.include_router(aliases_router(project, read_settings, provider_factory))
    app.include_router(rewrites_router(project, read_settings, provider_factory))
    app.include_router(reorganize_router(project, read_settings, provider_factory))
    app.include_router(world_router(project, read_settings, provider_factory))
    app.include_router(memories_router(project, read_settings, provider_factory))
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
        return FileResponse(STATIC / "index.html", headers=REVALIDATE)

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
        return Library(
            worlds=project.worlds(),
            campaigns=project.campaigns(),
            model=settings.game.model,
            num_ctx=settings.game.options.num_ctx,
            memory_data_collection=settings.memory_data_collection,
        )

    @app.post("/api/settings/models")
    def installed_models(request: ModelCatalogRequest) -> ModelCatalog:
        return ModelCatalog(models=list_ollama_models(request.base_url))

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

    def check_time_date(campaign: Campaign, since: StoryDate | None) -> None:
        if since is not None and since != campaign.date:
            raise AppError("error.time.date_changed", status_code=409)

    @app.post("/api/campaigns/{campaign_id}/time")
    def pass_campaign_time(campaign_id: Slug, advance: CampaignTime) -> Campaign:
        with whole_campaign(campaign_id):
            campaign = project.campaign(campaign_id)
            check_time_date(campaign, advance.since)
            if any(scene.campaign == campaign_id for scene in project.summaries()):
                raise AppError("error.time.choose_scene", status_code=409)
            campaign.date = advance.apply(campaign.date)
            project.save_campaign(campaign)
            return campaign

    def move_time(
        session_id: Slug, advance: TimeProgress, *, ending: bool = False, next_scene: SceneSelection | None = None,
    ) -> SceneTime:
        campaign_id = project.read(session_id).campaign
        with whole_campaign(campaign_id):
            session = project.read(session_id)
            campaign = project.campaign(campaign_id)
            check_time_date(campaign, advance.since)
            if advance.expected_updated_at is not None and session.updated_at != advance.expected_updated_at:
                raise AppError("error.scene.changed", status_code=409)
            if ending and session.closed:
                raise SceneClosed("error.scene.already_closed")
            if session.closed and any(scene.campaign == campaign_id and not scene.closed for scene in project.summaries()):
                raise AppError("error.time.choose_scene", status_code=409)

            arrived = campaign.model_copy(update={"date": advance.apply(campaign.date)})
            next_session = None
            files = time_files(project, session, advance.azioni)
            if next_scene is not None:
                if next_scene.campaign != campaign_id:
                    raise AppError("error.scene.changed", status_code=409)
                if advance.note and not advance.azioni and not next_scene.time_note:
                    next_scene = next_scene.model_copy(update={"time_note": advance.note})
                next_session = project.prepare_scene(next_scene, arrived, partial(adapt_opening, actions=advance.azioni))
                files.append(project.scene_path(next_session))

            # Keep the archives stable through the snapshot, writes and any rollback, in checkpoint lock order.
            with WORLD_LOCK, ARCHIVE_LOCK, time_writes(project, files) as new_checkpoints:
                def checkpoint(saved_scene: Session, name: str) -> None:
                    saved = save_checkpoint(project, saved_scene.id, "auto", name)
                    new_checkpoints.append(checkpoints_dir(project, campaign) / saved.id)

                if ending:
                    checkpoint(session, "Fine scena")
                if advance.azioni:
                    apply_offscreen(project, session, OffscreenPlan(azioni=advance.azioni), date=arrived.date)

                if ending:
                    if next_session is not None:
                        project.save(next_session)
                        arrived.player = next_session.player
                    project.save_campaign(arrived)
                    if next_session is not None:
                        checkpoint(next_session, "Inizio scena")
                    project.close_scene(session)
                elif session.closed:
                    project.save_campaign(arrived)
                else:
                    session, arrived = project.pass_time(session_id, advance)
                    checkpoint(session, "Passa il tempo")
            return SceneTime(session=session, campaign=arrived, next_session=next_session)

    @app.post("/api/sessions/{session_id}/end")
    def end_scene(session_id: Slug, advance: EndSceneProgress) -> SceneTime:
        return move_time(session_id, advance, ending=True, next_scene=advance.next_scene)

    @app.post("/api/sessions/{session_id}/time")
    def pass_time(session_id: Slug, skip: TimeProgress) -> SceneTime:
        return move_time(session_id, skip)

    @app.post("/api/campaigns", status_code=status.HTTP_201_CREATED)
    def start_campaign(request: CampaignRequest) -> Campaign:
        return project.create_campaign(request)

    @app.get("/api/campaigns/{campaign_id}")
    def campaign_info(campaign_id: Slug) -> Campaign:
        return project.campaign(campaign_id)

    @app.get("/api/sessions")
    def sessions() -> list[SessionSummary]:
        return project.summaries()

    @app.post("/api/sessions", status_code=status.HTTP_201_CREATED)
    def start_session(selection: SceneSelection) -> Session:
        with campaign_change(selection.campaign):
            session = project.create(selection, adapt_opening)
            save_checkpoint(project, session.id, "auto", "Inizio scena")
            return session

    @app.delete("/api/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
    def remove_scene(session_id: Slug) -> None:
        trash_open_scene(project, session_id)

    @app.get("/api/sessions/{session_id}")
    def session_info(session_id: Slug) -> Session:
        return project.read(session_id)

    @app.get("/api/sessions/{session_id}/character")
    def session_character_notes(session_id: Slug, character: Slug | None = None) -> CharacterNotes:
        session = project.read(session_id)
        return project.character_notes(session, scene_character(session, character))

    @app.get("/api/sessions/{session_id}/context")
    def session_context(session_id: Slug) -> ContextUsage:
        session = project.read(session_id)
        settings = read_settings()
        return context_usage(scene_prompt(session, recorded_state(session, settings), settings), session, settings)

    def open_session(session_id: Slug, expected: int | None) -> Session:
        session = project.read(session_id)
        if session.closed:
            raise AppError("error.scene.closed_open_new", status_code=409)
        if expected is not None and expected != len(session.messages):
            raise AppError("error.scene.changed", status_code=409)
        return session

    def editable_session(session_id: Slug, expected: int) -> Session:
        session = open_session(session_id, expected)
        reason = last_turn_lock(project, session)
        if reason:
            raise AppError(reason, status_code=409)
        return session

    def validate_entrants(session: Session, characters: list[Slug]) -> None:
        if set(characters) & set(session.present_characters()):
            raise AppError("error.scene.character_already_present", status_code=409)
        for character in set(characters) & session.character_exits.keys():
            if read_memories(project, session, character).analyzed_messages < session.character_exits[character]:
                raise AppError("error.scene.exit_memories_pending", status_code=409)
        for character in characters:
            project.card(session.world, "characters", character)

    def narrate(
        claim: Claim, session_id: Slug, session: Session, history: Session, turn: Message,
        finish: Callable[[Session, str], None] | None = None, direction: str | None = None,
    ) -> StreamingResponse:
        """Stream the reply to the turn after history, then update and save the scene.

        The scene stays claimed until the reply ends; an error before the reply releases it at once.
        """
        try:
            settings = read_settings()
            recorded = recorded_state(history, settings)
            system = scene_prompt(
                history, recorded, settings, entering=turn.character_intros, leaving=turn.character_outros,
            )
            if turn.character_outros:
                names = [project.npc_name(history, character) for character in turn.character_outros]
                system += f"\n\n# Uscita dei PNG\n{group_text(CHARACTER_EXIT_INSTRUCTIONS, names)}"
            elif turn.character_intros:
                names = [project.npc_name(history, character) for character in turn.character_intros]
                instructions = CHARACTER_ENTRANCE_INSTRUCTIONS if turn.opening_pass else ENTRANCE_AFTER_PLAYER_INSTRUCTIONS
                system += f"\n\n# Ingresso dei PNG\n{group_text(instructions, names)}"
            elif turn.opening_pass:
                system += f"\n\n# Turno passato\n{PASS_TURN_INSTRUCTIONS}"
                if turn.direction:
                    system += f"\nIndicazione del giocatore per questo tratto: {turn.direction}"
            elif turn.out_of_game:
                system += f"\n\n# Fuori gioco\n{OUT_OF_GAME_INSTRUCTIONS}"
            if direction:
                system += f"\n\n# Regia per questa versione\nRiscrivi la risposta seguendo questa indicazione del giocatore: {direction}"
            content = model_content(turn)
            if turn.out_of_game:
                content += f"\n\n{OUT_OF_GAME_REMINDER}"
            if needs_compaction(system, history, content, settings):
                consolidate_scene(session_id, settings, len(history.messages))
            summary_log = partial(record_summary, session_id) if settings.memory_data_collection else None
            prepared = prepare_turn(system, history, content, settings, provider_factory, recorded, summary_log)
            pieces = stream_chat(provider_factory(settings.game), prepared.messages)
        except BaseException:
            end_turn(claim, session_id)
            raise

        def save(text: str, prompt_tokens: int | None) -> Session:
            if turn.out_of_game:
                text = out_of_game_answer(text)
            if finish is None:
                if session.messages:
                    session.messages[-1].drop_variants()
                session.messages.extend((turn, Message(role="assistant", content=text, out_of_game=turn.out_of_game)))
                for character in turn.character_outros:
                    session.character_exits[character] = len(session.messages)
            else:
                finish(session, text)
            session.compaction = prepared.compaction
            record_prompt_usage(session, prepared, settings, prompt_tokens)
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

        def lines() -> Iterator[str]:
            try:
                yield from reply_events(
                    pieces, lambda: session_id in stop_requests, save, settings.language,
                    require_complete=bool(turn.character_intros or turn.character_outros),
                )
            finally:
                end_turn(claim, session_id)

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @app.post("/api/sessions/{session_id}/turn")
    def play_turn(session_id: Slug, turn: PlayerTurn) -> StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, turn.expected_message_count)
            if turn.pass_turn and (not session.messages or session.messages[-1].role != "assistant"):
                raise AppError("error.turn.pass_unavailable", status_code=409)
            if turn.character_intros:
                validate_entrants(session, turn.character_intros)
        except BaseException:
            end_turn(claim, session_id)
            raise

        if turn.pass_turn:
            message = Message(role="user", content="Il giocatore passa il turno.", opening_pass=True, direction=turn.content)
        else:
            message = Message(
                role="user", content=turn.content, out_of_game=turn.out_of_game, character_intros=turn.character_intros,
            )
            for character in turn.character_intros:
                session.add_character(character, len(session.messages) + 1)
        return narrate(claim, session_id, session, session, message)

    @app.post("/api/sessions/{session_id}/characters", response_model=None)
    def add_scene_characters(session_id: Slug, request: SceneCharacters) -> Session | StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, request.expected_message_count)
            validate_entrants(session, request.characters)
            if request.start is not None:
                if request.start >= len(session.messages) or session.messages[request.start].opening_pass:
                    raise AppError("error.scene.character_start_invalid", status_code=422)
                if (request.expected_start_content is not None
                        and session.messages[request.start].content != request.expected_start_content):
                    raise AppError("error.scene.changed", status_code=409)
                for character in request.characters:
                    session.add_character(character, request.start)
                session.updated_at = datetime.now(UTC)
                project.save(session)
                end_turn(claim, session_id)
                return session
            if session.messages and session.messages[-1].role != "assistant":
                raise AppError("error.scene.awaiting_reply", status_code=422)
            names = [project.npc_name(session, character) for character in request.characters]
        except BaseException:
            end_turn(claim, session_id)
            raise

        message = Message(
            role="user", content=group_text("Richiesta fuori gioco: fai entrare in scena {names}.", names),
            opening_pass=True, character_intros=request.characters,
        )
        for character in request.characters:
            session.add_character(character, len(session.messages) + 1)
        return narrate(claim, session_id, session, session, message)

    @app.post("/api/sessions/{session_id}/characters/{character}/exit", response_model=None)
    def exit_scene_character(session_id: Slug, character: Slug, request: SceneExit) -> Session | StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, request.expected_message_count)
            if character not in session.present_characters():
                raise AppError("error.scene.character_absent", status_code=409)
            if request.message is not None:
                if (request.message >= len(session.messages) or session.messages[request.message].role != "assistant"
                        or request.message < session.character_starts[character]):
                    raise AppError("error.scene.character_exit_invalid", status_code=422)
                session.character_exits[character] = request.message + 1
                session.updated_at = datetime.now(UTC)
                project.save(session)
                end_turn(claim, session_id)
                return session
            if not session.messages or session.messages[-1].role != "assistant":
                raise AppError("error.scene.awaiting_reply", status_code=422)
            name = project.npc_name(session, character)
        except BaseException:
            end_turn(claim, session_id)
            raise

        message = Message(
            role="user", content=f"Richiesta fuori gioco: fai uscire di scena {name}.",
            opening_pass=True, character_outros=[character],
        )
        return narrate(claim, session_id, session, session, message)

    @app.post("/api/sessions/{session_id}/regenerate")
    def regenerate(session_id: Slug, request: Regeneration) -> StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = editable_session(session_id, request.expected_message_count)
            message = session.messages[-2]
            if message.opening_pass and (message.character_intros or message.character_outros) and request.content is not None:
                raise AppError("error.turn.character_entrance_edit", status_code=409)
        except BaseException:
            claim.release()
            raise
        if request.content is not None:
            message = message.model_copy(update={"content": request.content, "opening_pass": False, "direction": None})
        history = session.model_copy(update={"messages": session.messages[:-2]})

        def finish(scene: Session, text: str) -> None:
            reply = scene.messages[-1]
            if scene.messages[-2].opening_pass != message.opening_pass:
                reply.content = text
                reply.drop_variants()
            else:
                add_variant(reply, text, request.direction or "")
            scene.messages[-2] = message

        return narrate(claim, session_id, session, history, message, finish, request.direction)

    @app.post("/api/sessions/{session_id}/stop", status_code=status.HTTP_204_NO_CONTENT)
    def stop_reply(session_id: Slug) -> None:
        if CLAIMS.holds(("scene", session_id)):
            stop_requests.add(session_id)

    @app.get("/api/sessions/{session_id}/last-turn")
    def last_turn(session_id: Slug) -> LastTurn:
        reason = last_turn_lock(project, project.read(session_id))
        return LastTurn(editable=reason is None, reason=translate(current_language(), reason) if reason else None)

    @app.put("/api/sessions/{session_id}/variant")
    def choose_variant(session_id: Slug, choice: VariantChoice) -> Session:
        with scene_turn(session_id):
            session = editable_session(session_id, choice.expected_message_count)
            reply = session.messages[-1]
            if choice.index >= len(reply.variants):
                raise AppError("error.reply.variant_not_found", status_code=404)
            selected = reply.variants[choice.index]
            if reply.content != selected:
                reply.content = selected
                session.updated_at = datetime.now(UTC)
                project.save(session)
            return session

    @app.put("/api/sessions/{session_id}/reply")
    def edit_reply(session_id: Slug, edit: ReplyEdit) -> Session:
        with scene_turn(session_id):
            session = editable_session(session_id, edit.expected_message_count)
            reply = session.messages[-1]
            if reply.variants:
                reply.variants[reply.variants.index(reply.content)] = edit.content
            reply.content = edit.content
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    app.mount("/static", RevalidatedStaticFiles(directory=STATIC, check_dir=False), name="static")
    return app


app = create_app()
