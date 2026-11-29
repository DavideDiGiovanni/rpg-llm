import hashlib
import os
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from threading import Lock

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, ValidationError

from app.i18n import DEFAULT_LANGUAGE, AppError, Language
from app.ollama_catalog import list_ollama_models
from app.provider import MEMORY_TEMPERATURE, Settings
from app.storage import Project


class SettingsSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: Settings
    revision: str
    # The temperature of the Memory profile's Default preset, which the page shows for that preset.
    memory_temperature: float = MEMORY_TEMPERATURE


class LanguageChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Language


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
    handle = NamedTemporaryFile(dir=temporary_dir, delete=False)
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


def validate_model_changes(current: Settings, submitted: Settings) -> None:
    catalogs: dict[str, list[str]] = {}
    for before, after in ((current.game, submitted.game), (current.memory, submitted.memory)):
        address = str(after.base_url)
        if (before.provider, before.base_url, before.model) == (after.provider, after.base_url, after.model):
            continue
        if after.provider != "ollama":
            raise AppError("error.provider.unsupported", status_code=422, provider=after.provider)
        if address not in catalogs:
            catalogs[address] = list_ollama_models(address)
        if after.model not in catalogs[address]:
            raise AppError("error.settings.model_not_installed", status_code=422, model=after.model)


def settings_router(project: Project) -> APIRouter:
    path = project.settings_path
    router = APIRouter(prefix="/api/settings")
    write_lock = Lock()

    @router.get("")
    def get_settings() -> SettingsSnapshot:
        contents = settings_bytes(path)
        return SettingsSnapshot(settings=load_settings(contents), revision=settings_revision(contents))

    def write(updated: Settings, revision: str) -> SettingsSnapshot:
        contents = (updated.model_dump_json(indent=2) + "\n").encode("utf-8")
        try:
            with write_lock:
                save_settings(path, project.root / ".local" / "settings-writes", contents, revision)
        except OSError as error:
            raise AppError("error.settings.save_failed", status_code=500) from error
        return SettingsSnapshot(settings=updated, revision=settings_revision(contents))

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

    @router.put("")
    def put_settings(snapshot: SettingsSnapshot) -> SettingsSnapshot:
        if "memory" not in snapshot.settings.model_fields_set:
            raise AppError("error.settings.missing_memory_profile", status_code=422)
        current_contents = settings_bytes(path)
        require_revision(current_contents, snapshot.revision)
        current = load_settings(current_contents)
        validate_model_changes(current, snapshot.settings)
        updated = current.with_profiles(snapshot.settings.game, snapshot.settings.memory)
        if "compaction_threshold" in snapshot.settings.model_fields_set:
            updated.compaction_threshold = snapshot.settings.compaction_threshold
        return write(updated, snapshot.revision)

    return router
