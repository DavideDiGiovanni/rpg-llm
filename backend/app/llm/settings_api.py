import hashlib
import os
from contextvars import ContextVar
from ipaddress import ip_address
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from threading import Lock

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.models import SceneMode, Slug
from app.core.storage import Project
from app.i18n import DEFAULT_LANGUAGE, AppError, Language, translate
from app.llm.chatgpt_auth import ChatGPTAuth
from app.llm.chatgpt_provider import list_chatgpt_models
from app.llm.ollama_catalog import list_ollama_models
from app.llm.provider import MEMORY_TEMPERATURE, GameProfile, MemoryVoice, ProfileRole, Settings, default_ollama_profile


chatgpt_local = ContextVar("chatgpt_local", default=False)


class SettingsSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: Settings
    revision: str
    # The temperature of the Memory profile's Default preset, which the page shows for that preset.
    memory_temperature: float = MEMORY_TEMPERATURE
    game_context_limit: int | None = None
    ollama_defaults: dict[ProfileRole, GameProfile] = Field(default_factory=dict)

    @classmethod
    def from_settings(cls, settings: Settings, contents: bytes):
        return cls(
            settings=settings, revision=settings_revision(contents), game_context_limit=settings.game.options.num_ctx,
            ollama_defaults={
                "game": settings.ollama_profiles.get("game") or default_ollama_profile("game"),
                "memory": settings.ollama_profiles.get("memory") or default_ollama_profile("memory"),
            },
        )


class LanguageChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Language


class MemoryVoiceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    voice: MemoryVoice


class SceneModeChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: SceneMode


class CampaignChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campaign: Slug


class DataCollectionChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


def settings_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as error:
        raise AppError("error.settings.missing_file", status_code=500) from error
    except OSError as error:
        raise AppError("error.settings.unreadable", status_code=500) from error


def interface_language(path: Path) -> Language:
    """The interface language from settings.json; English while the file is missing or invalid."""
    try:
        return Settings.read(path).language
    except (OSError, ValidationError):
        return DEFAULT_LANGUAGE


def settings_revision(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def require_revision(contents: bytes, expected_revision: str) -> None:
    if settings_revision(contents) != expected_revision:
        raise AppError("error.settings.changed", status_code=409)


def save_settings(path: Path, temporary_dir: Path, contents: bytes, expected_revision: str) -> None:
    temporary_dir.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=temporary_dir, delete=False)  # noqa: SIM115
    temporary = Path(handle.name)
    try:
        with handle:
            os.fchmod(handle.fileno(), S_IMODE(path.stat().st_mode))
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
        require_revision(settings_bytes(path), expected_revision)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def load_settings(contents: bytes) -> Settings:
    try:
        return Settings.from_file_contents(contents)
    except ValidationError as error:
        issue = error.errors()[0]
        field = ".".join(str(part) for part in issue["loc"]) or "JSON"
        raise AppError("error.settings.invalid", status_code=500, field=field, issue=issue["msg"]) from error


def validate_model_changes(current: Settings, submitted: Settings, auth: ChatGPTAuth) -> None:
    catalogs: dict[str, list[str]] = {}
    chatgpt_models = None
    for before, after in ((current.game, submitted.game), (current.memory, submitted.memory)):
        if after.provider == "chatgpt":
            if (before.provider, before.model, before.reasoning_effort) == (
                after.provider, after.model, after.reasoning_effort,
            ):
                continue
            if not chatgpt_local.get():
                raise AppError("error.chatgpt.local_only", status_code=403)
            if chatgpt_models is None:
                chatgpt_models = {model.id: model for model in list_chatgpt_models(auth)}
            model = chatgpt_models.get(after.model)
            if model is None:
                raise AppError("error.chatgpt.model_unavailable", status_code=422, model=after.model)
            if after.reasoning_effort is not None and after.reasoning_effort not in model.reasoning_efforts:
                raise AppError("error.chatgpt.effort_unavailable", status_code=422)
            continue
        address = str(after.base_url)
        if (before.provider, before.base_url, before.model) == (after.provider, after.base_url, after.model):
            continue
        if after.provider != "ollama":
            raise AppError("error.provider.unsupported", status_code=422, provider=after.provider)
        if address not in catalogs:
            catalogs[address] = list_ollama_models(address)
        if after.model not in catalogs[address]:
            raise AppError("error.settings.model_not_installed", status_code=422, model=after.model)


def settings_router(project: Project, auth: ChatGPTAuth | None = None) -> APIRouter:
    if auth is None:
        auth = ChatGPTAuth(project.root)
    path = project.settings_path
    router = APIRouter(prefix="/api/settings")
    write_lock = Lock()

    @router.get("")
    def get_settings() -> SettingsSnapshot:
        contents = settings_bytes(path)
        return SettingsSnapshot.from_settings(load_settings(contents), contents)

    def write(updated: Settings, revision: str) -> SettingsSnapshot:
        contents = (updated.model_dump_json(indent=2) + "\n").encode("utf-8")
        try:
            with write_lock:
                save_settings(path, project.root / ".local" / "settings-writes", contents, revision)
        except OSError as error:
            raise AppError("error.settings.save_failed", status_code=500) from error
        return SettingsSnapshot.from_settings(updated, contents)

    @router.put("/language")
    def put_language(choice: LanguageChoice) -> SettingsSnapshot:
        contents = settings_bytes(path)
        updated = load_settings(contents)
        updated.language = choice.language
        return write(updated, settings_revision(contents))

    @router.put("/data-collection")
    def put_data_collection(choice: DataCollectionChoice) -> SettingsSnapshot:
        contents = settings_bytes(path)
        updated = load_settings(contents)
        updated.memory_data_collection = choice.enabled
        return write(updated, settings_revision(contents))

    @router.put("/memory-voice")
    def put_memory_voice(choice: MemoryVoiceChoice) -> SettingsSnapshot:
        contents = settings_bytes(path)
        updated = load_settings(contents)
        updated.memory_voice = choice.voice
        return write(updated, settings_revision(contents))

    @router.put("/scene-mode")
    def put_scene_mode(choice: SceneModeChoice) -> SettingsSnapshot:
        contents = settings_bytes(path)
        updated = load_settings(contents)
        updated.scene_mode = choice.mode
        return write(updated, settings_revision(contents))

    @router.put("/last-campaign")
    def put_last_campaign(choice: CampaignChoice) -> SettingsSnapshot:
        contents = settings_bytes(path)
        updated = load_settings(contents)
        updated.last_campaign = choice.campaign
        return write(updated, settings_revision(contents))

    @router.put("")
    def put_settings(snapshot: SettingsSnapshot) -> SettingsSnapshot:
        if "memory" not in snapshot.settings.model_fields_set:
            raise AppError("error.settings.missing_memory_profile", status_code=422)
        current_contents = settings_bytes(path)
        require_revision(current_contents, snapshot.revision)
        current = load_settings(current_contents)
        validate_model_changes(current, snapshot.settings, auth)
        if "chatgpt_game_context" in snapshot.settings.model_fields_set:
            current.chatgpt_game_context = snapshot.settings.chatgpt_game_context
        updated = current.with_profiles(snapshot.settings.game, snapshot.settings.memory)
        if "compaction_threshold" in snapshot.settings.model_fields_set:
            updated.compaction_threshold = snapshot.settings.compaction_threshold
        if "ollama_keep_alive" in snapshot.settings.model_fields_set:
            updated.ollama_keep_alive = snapshot.settings.ollama_keep_alive
        if "verbosity" in snapshot.settings.model_fields_set:
            updated.verbosity = snapshot.settings.verbosity
        return write(updated, snapshot.revision)

    return router


def is_local_chatgpt_request(request: Request) -> bool:
    try:
        local_client = request.client is not None and ip_address(request.client.host).is_loopback
        host = request.url.hostname
        local_host = host == "localhost" or (host is not None and ip_address(host).is_loopback)
    except ValueError:
        local_client = local_host = False
    origin = request.headers.get("origin")
    return bool(
        local_client and local_host
        and request.headers.get("sec-fetch-site") in (None, "none", "same-origin")
        and (origin is None or origin == f"{request.url.scheme}://{request.url.netloc}")
    )


async def chatgpt_request_scope(request: Request):
    token = chatgpt_local.set(is_local_chatgpt_request(request))
    try:
        yield
    finally:
        chatgpt_local.reset(token)


def local_chatgpt_request(response: Response) -> None:
    if not chatgpt_local.get():
        raise AppError("error.chatgpt.local_only", status_code=403)
    response.headers["Cache-Control"] = "no-store"


def chatgpt_router(project: Project, auth: ChatGPTAuth) -> APIRouter:
    router = APIRouter(prefix="/api/chatgpt", dependencies=[Depends(local_chatgpt_request)])

    @router.get("/status")
    def status():
        connection = auth.status()
        if connection.get("error"):
            connection["error"] = translate(interface_language(project.settings_path), connection["error"])
        return connection

    @router.post("/connect")
    def connect():
        return {"url": auth.connect()}

    @router.get("/models")
    def models():
        return {"models": list_chatgpt_models(auth)}

    @router.post("/disconnect")
    def disconnect():
        auth.disconnect()
        return status()

    return router
