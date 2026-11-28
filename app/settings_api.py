import hashlib
import os
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from threading import Lock

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, ValidationError

from app.ollama_catalog import CatalogError, list_ollama_models
from app.provider import Settings
from app.storage import Project


class SettingsSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: Settings
    revision: str


def settings_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError as error:
        raise HTTPException(status_code=500, detail="Il file settings.json è assente.") from error
    except OSError as error:
        raise HTTPException(status_code=500, detail="Impossibile leggere settings.json.") from error


def settings_revision(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


def require_revision(contents: bytes, expected_revision: str) -> None:
    if settings_revision(contents) != expected_revision:
        raise HTTPException(
            status_code=409,
            detail="settings.json è cambiato. Ricarica le impostazioni prima di salvare.",
        )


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
        detail = f"Configurazione settings.json non valida in {field}. {issue['msg']}"
        raise HTTPException(status_code=500, detail=detail) from error


def validate_model_changes(current: Settings, submitted: Settings) -> None:
    catalogs: dict[str, list[str]] = {}
    for before, after in ((current.game, submitted.game), (current.memory, submitted.memory)):
        address = str(after.base_url)
        if (before.provider, before.base_url, before.model) == (after.provider, after.base_url, after.model):
            continue
        if after.provider != "ollama":
            raise HTTPException(status_code=422, detail=f"Provider {after.provider} non supportato.")
        if address not in catalogs:
            try:
                catalogs[address] = list_ollama_models(address)
            except CatalogError as error:
                raise HTTPException(status_code=502, detail=str(error)) from error
        if after.model not in catalogs[address]:
            raise HTTPException(status_code=422, detail=f"Il modello {after.model} non è installato su Ollama.")


def settings_router(project: Project) -> APIRouter:
    path = project.settings_path
    router = APIRouter(prefix="/api/settings")
    write_lock = Lock()

    @router.get("")
    def get_settings() -> SettingsSnapshot:
        contents = settings_bytes(path)
        return SettingsSnapshot(settings=load_settings(contents), revision=settings_revision(contents))

    @router.put("")
    def put_settings(snapshot: SettingsSnapshot) -> SettingsSnapshot:
        if "memory" not in snapshot.settings.model_fields_set:
            raise HTTPException(status_code=422, detail="Manca il profilo Memoria nelle impostazioni.")
        current_contents = settings_bytes(path)
        require_revision(current_contents, snapshot.revision)
        current = load_settings(current_contents)
        validate_model_changes(current, snapshot.settings)
        updated = current.with_profiles(snapshot.settings.game, snapshot.settings.memory)
        if "compaction_threshold" in snapshot.settings.model_fields_set:
            updated.compaction_threshold = snapshot.settings.compaction_threshold
        contents = (updated.model_dump_json(indent=2) + "\n").encode("utf-8")
        try:
            with write_lock:
                save_settings(path, project.root / ".local" / "settings-writes", contents, snapshot.revision)
        except OSError as error:
            raise HTTPException(status_code=500, detail="Impossibile salvare settings.json.") from error
        return SettingsSnapshot(settings=updated, revision=settings_revision(contents))

    return router
