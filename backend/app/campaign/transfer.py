"""Export of a campaign or a world as a zip archive, import of such an archive, and deletion of a campaign."""

import os
import re
import stat
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from shutil import move, rmtree
from tempfile import NamedTemporaryFile
from typing import IO
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile, ZipInfo

from fastapi import APIRouter, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ValidationError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from app.campaign.checkpoints import numbered_name
from app.core.legacy import LEGACY_PLAYERS, LEGACY_WORLDS, migrate_world_cards, modern_card, modern_path
from app.core.models import SLUG_PATTERN, Campaign, CardSource, Session, Slug
from app.core.storage import CAMPAIGN_FILE, CAMPAIGNS, SCENES, WORLD_CARD, WORLDS, Project, slugify, write_atomically
from app.core.tasks import whole_campaign
from app.i18n import AppError, translate
from app.llm.settings_api import interface_language
from app.memories.archive import ARCHIVE_LOCK
from app.world.aliases import ALIAS_LOCK
from app.world.state import WORLD_LOCK


MAX_IMPORT_BYTES = 500 * 1024 * 1024
ARCHIVE_TYPES = ("application/zip", "application/x-zip-compressed", "application/octet-stream")
TOO_LARGE = "error.import.too_large"

# The files of an archive below its world folder, by path relative to it.
ArchiveFiles = dict[PurePosixPath, ZipInfo]


class TransferError(AppError):
    status_code = 422


class SkippedCampaign(BaseModel):
    name: str
    reason: str


class ImportResult(BaseModel):
    world: Slug
    world_created: bool
    campaigns: list[Campaign]
    skipped: list[SkippedCampaign]
    added_files: int
    # The files of the archive that differ from those already in the project, which stay as they are.
    different_files: list[str]


def temporary_archive(project: Project) -> tuple[Path, IO[bytes]]:
    folder = project.root / ".local" / "writes"
    folder.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=folder, suffix=".zip", delete=False)  # noqa: SIM115
    return Path(handle.name), handle


def world_files(world_dir: Path, campaigns: list[str]) -> list[Path]:
    """The files of the world, with only the given campaigns; symbolic links stay out."""
    found = []
    for folder, subfolders, names in os.walk(world_dir):
        current = Path(folder)
        subfolders.sort()
        if current == world_dir / CAMPAIGNS:
            subfolders[:] = [name for name in subfolders if name in campaigns]
            continue
        for name in sorted(names):
            path = current / name
            if path.is_file() and not path.is_symlink():
                found.append(path)
    return found


def export_archive(project: Project, world: Slug, campaigns: list[str]) -> Path:
    """Write the world and the given campaigns to a temporary zip file, with the layout of the project."""
    project.world_card(CardSource(world))
    world_dir = project.worlds_dir / world
    path, handle = temporary_archive(project)
    try:
        # The locks keep memories, world state and aliases consistent while they are copied.
        with WORLD_LOCK, ARCHIVE_LOCK, ALIAS_LOCK, handle, ZipFile(handle, "w", ZIP_DEFLATED) as archive:
            for file in world_files(world_dir, campaigns):
                archive.write(file, f"{WORLDS}/{world}/{file.relative_to(world_dir).as_posix()}")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def archive_response(path: Path, name: str) -> FileResponse:
    return FileResponse(path, media_type="application/zip", filename=f"{name}.zip",
                        background=BackgroundTask(path.unlink, missing_ok=True))


def archive_members(archive: ZipFile) -> tuple[Slug, ArchiveFiles, bool]:
    """The world of the archive, its files and whether it has the Italian layout, refusing anything outside a world."""
    world = root = None
    files: ArchiveFiles = {}
    total = 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        if stat.S_ISLNK(info.external_attr >> 16):
            raise TransferError("error.import.symlink", file=info.filename)
        parts = info.filename.split("/")
        if "\\" in info.filename or len(parts) < 3 or parts[0] not in (WORLDS, LEGACY_WORLDS) \
                or any(part in ("", ".", "..") for part in parts) or not re.fullmatch(SLUG_PATTERN, parts[1]):
            raise TransferError("error.import.path_not_allowed", file=info.filename)
        if world is None:
            world, root = parts[1], parts[0]
        elif (world, root) != (parts[1], parts[0]):
            raise TransferError("error.import.several_worlds")
        total += info.file_size
        if total > MAX_IMPORT_BYTES:
            raise TransferError(TOO_LARGE)
        relative = PurePosixPath(*(modern_path(parts[2:]) if root == LEGACY_WORLDS else parts[2:]))
        # Player cards come from before every character could be played: neither worlds nor campaigns are converted.
        if relative.parts[0] == LEGACY_PLAYERS or (relative.parts[0] == CAMPAIGNS and relative.parts[2:3] == (LEGACY_PLAYERS,)):
            raise TransferError("error.import.player_cards")
        files[relative] = info
    if world is None:
        raise TransferError("error.import.empty")
    if PurePosixPath(WORLD_CARD) not in files:
        raise TransferError("error.import.missing_world_card", file=WORLD_CARD)
    return world, files, root == LEGACY_WORLDS


def campaign_groups(files: ArchiveFiles) -> dict[str, ArchiveFiles]:
    """The files of each campaign of the archive, by path relative to the campaign folder."""
    groups: dict[str, ArchiveFiles] = {}
    for relative, info in files.items():
        if relative.parts[0] != CAMPAIGNS:
            continue
        if len(relative.parts) < 3 or not re.fullmatch(SLUG_PATTERN, relative.parts[1]):
            raise TransferError("error.import.path_not_allowed", file=info.filename)
        groups.setdefault(relative.parts[1], {})[PurePosixPath(*relative.parts[2:])] = info
    return groups


def read_campaign(archive: ZipFile, world: Slug, campaign_id: str, files: ArchiveFiles) -> tuple[Campaign, list[str]]:
    """The campaign of the archive and the ids of its scenes, once its data are valid."""
    info = files.get(PurePosixPath(CAMPAIGN_FILE))
    if info is None:
        raise TransferError("error.import.missing_campaign_file", campaign=campaign_id, file=CAMPAIGN_FILE)
    try:
        campaign = Campaign.model_validate_json(archive.read(info))
    except ValidationError as error:
        raise TransferError("error.import.invalid_campaign_file", campaign=campaign_id, file=CAMPAIGN_FILE) from error
    if campaign.id != campaign_id or campaign.world != world:
        raise TransferError("error.import.inconsistent_campaign", name=campaign.name)
    scenes = []
    for relative, info in files.items():
        if relative.parent != PurePosixPath(SCENES) or relative.suffix != ".json":
            continue
        try:
            scene = Session.model_validate_json(archive.read(info))
        except ValidationError as error:
            raise TransferError("error.import.invalid_scene", file=relative.name, name=campaign.name) from error
        if scene.id != relative.stem or scene.campaign != campaign.id or scene.world != world:
            raise TransferError("error.import.inconsistent_scene", file=relative.name, name=campaign.name)
        scenes.append(scene.id)
    return campaign, scenes


def extract(project: Project, archive: ZipFile) -> ImportResult:
    world, files, legacy = archive_members(archive)
    # Every campaign is checked before anything is written.
    campaigns = [
        (*read_campaign(archive, world, campaign_id, group), group)
        for campaign_id, group in campaign_groups(files).items()
    ]
    world_dir = project.worlds_dir / world
    result = ImportResult(world=world, world_created=not (world_dir / WORLD_CARD).is_file(), campaigns=[], skipped=[],
                          added_files=0, different_files=[])
    world_paths = [relative for relative in files if relative.parts[0] != CAMPAIGNS]
    # The world card goes last: a world interrupted midway does not appear in the library.
    for relative in sorted(world_paths, key=lambda relative: relative == PurePosixPath(WORLD_CARD)):
        target = world_dir.joinpath(*relative.parts)
        data = archive.read(files[relative])
        if legacy and relative.suffix == ".md":
            data = modern_card(data.decode("utf-8")).encode("utf-8")
        if target.exists():
            if not target.is_file() or target.read_bytes() != data:
                result.different_files.append(f"{world}/{relative}")
            continue
        write_atomically(project.root, target, data)
        result.added_files += 1
    migrate_world_cards(project, world)

    language = interface_language(project.settings_path)
    taken = {campaign.name for campaign in project.campaigns()}
    known_campaigns = {path.name for path in project.worlds_dir.glob(f"*/{CAMPAIGNS}/*")}
    known_scenes = {path.stem for path in project.worlds_dir.glob(f"*/{CAMPAIGNS}/*/{SCENES}/*.json")}
    for campaign, scenes, group in campaigns:
        if campaign.id in known_campaigns:
            reason = translate(language, "server.import.campaign_exists")
            result.skipped.append(SkippedCampaign(name=campaign.name, reason=reason))
            continue
        if known_scenes.intersection(scenes):
            reason = translate(language, "server.import.scenes_exist")
            result.skipped.append(SkippedCampaign(name=campaign.name, reason=reason))
            continue
        if campaign.name in taken:
            campaign.name = numbered_name(campaign.name, taken)
        taken.add(campaign.name)
        target = project.campaign_dir(world, campaign.id)
        try:
            for relative, info in group.items():
                if relative != PurePosixPath(CAMPAIGN_FILE):
                    write_atomically(project.root, target.joinpath(*relative.parts), archive.read(info))
            project.copy_world(campaign)
            # Saved last: the campaign appears in the list only once complete.
            project.save_campaign(campaign)
        except BaseException:
            rmtree(target, ignore_errors=True)
            raise
        result.campaigns.append(campaign)
    return result


def import_archive(project: Project, path: Path) -> ImportResult:
    """Add to the project what the archive holds and the project lacks, never overwriting a file."""
    try:
        with ZipFile(path) as archive:
            return extract(project, archive)
    except BadZipFile as error:
        raise TransferError("error.import.not_zip") from error


async def receive_archive(project: Project, request: Request) -> Path:
    content_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0].strip().lower()
    if content_type not in ARCHIVE_TYPES:
        raise AppError("error.import.wrong_type", status_code=415)
    content_length = request.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > MAX_IMPORT_BYTES:
        raise AppError(TOO_LARGE, status_code=413)
    path, handle = temporary_archive(project)
    try:
        size = 0
        with handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_IMPORT_BYTES:
                    raise AppError(TOO_LARGE, status_code=413)
                handle.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def delete_campaign(project: Project, campaign_id: Slug) -> Path:
    """Move the campaign folder to .trash/, from which it can be copied back."""
    campaign = project.campaign(campaign_id)
    target = project.root / ".trash" / campaign.world / CAMPAIGNS / campaign.id
    if target.exists():
        target = target.with_name(f"{campaign.id}-{datetime.now(UTC):%Y%m%d%H%M%S}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with WORLD_LOCK, ARCHIVE_LOCK, ALIAS_LOCK:
        move(project.campaign_dir(campaign.world, campaign.id), target)
    return target


def transfer_router(project: Project) -> APIRouter:
    router = APIRouter()

    @router.get("/api/campaigns/{campaign_id}/export")
    def export_campaign(campaign_id: Slug) -> FileResponse:
        campaign = project.campaign(campaign_id)
        path = export_archive(project, campaign.world, [campaign.id])
        return archive_response(path, slugify(campaign.name) or campaign.id)

    @router.get("/api/worlds/{world}/export")
    def export_world(world: Slug) -> FileResponse:
        campaigns = [campaign.id for campaign in project.campaigns() if campaign.world == world]
        path = export_archive(project, world, campaigns)
        return archive_response(path, slugify(project.display_name(project.worlds_dir / world / WORLD_CARD)) or world)

    @router.post("/api/import", status_code=status.HTTP_201_CREATED)
    async def import_upload(request: Request) -> ImportResult:
        path = await receive_archive(project, request)
        try:
            return await run_in_threadpool(import_archive, project, path)
        finally:
            path.unlink(missing_ok=True)

    @router.delete("/api/campaigns/{campaign_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete(campaign_id: Slug) -> None:
        campaign = project.campaign(campaign_id)
        with whole_campaign(campaign.id):
            delete_campaign(project, campaign.id)

    return router
