"""Saves of a campaign at a point of a scene, called checkpoints in the code, and loading one into a new campaign."""

import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from shutil import copy2, copytree, ignore_patterns, rmtree
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, status
from pydantic import AwareDatetime, BaseModel, NonNegativeInt, StringConstraints, ValidationError

from app.core.models import Campaign, CampaignName, CampaignOrigin, MissingFile, ProjectDataError, Session, Slug
from app.core.storage import (
    CAMPAIGN_FILE,
    CHARACTERS,
    GALLERY_FOLDER,
    LOCATIONS,
    SCENES,
    WORLD_CARD,
    Project,
    read_text,
    write_atomically,
)
from app.core.story_time import StoryDate
from app.core.tasks import whole_campaign
from app.i18n import AppError
from app.memories.archive import ARCHIVE_LOCK, MEMORY_FILE
from app.memories.models import MemoryArchive
from app.world.aliases import ALIAS_FILE, ALIAS_LOCK
from app.world.state import WORLD_LOCK, WORLD_STATE_FILE, WORLD_STATE_PAGE, WorldArchive


CHECKPOINTS = "checkpoints"
CHECKPOINT_FILE = "checkpoint.json"
SCENE_FILE = "scene.json"
WORLD_FILES = (WORLD_STATE_FILE, WORLD_STATE_PAGE, ALIAS_FILE)
NPC_FOLDER = "characters"
PORTRAITS_FILE = "portraits.json"
# A save leaves out the images of the campaign's characters and locations: they would be copied at every automatic save.
WITHOUT_PORTRAITS = ignore_patterns(GALLERY_FOLDER, PORTRAITS_FILE)
# The end of the last scene and the start of the current one.
AUTOSAVES_KEPT = 2
NUMBER_SUFFIX = re.compile(r" \(\d+\)$")
logger = logging.getLogger(__name__)

CheckpointName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class Checkpoint(BaseModel):
    id: Slug
    name: CheckpointName
    session: Slug
    message_count: NonNegativeInt
    date: StoryDate | None = None
    created_at: AwareDatetime
    kind: Literal["manual", "auto"]
    # The scenes of the campaign when the checkpoint was saved: a loaded campaign keeps them.
    scenes: list[Slug]


class CheckpointRequest(BaseModel):
    name: CheckpointName


class LoadRequest(BaseModel):
    """The name of the campaign a load creates; without one, the app gives it."""

    name: CampaignName | None = None


class CampaignNameView(BaseModel):
    name: str


class LoadedCampaign(BaseModel):
    """The new campaign that continues from a checkpoint, and its scene to open."""

    campaign: Campaign
    session: Session


class CheckpointError(AppError):
    status_code = 422


def checkpoints_dir(project: Project, campaign: Campaign) -> Path:
    return project.campaign_dir(campaign.world, campaign.id) / CHECKPOINTS


def save_checkpoint(project: Project, session_id: Slug, kind: Literal["manual", "auto"], name: str) -> Checkpoint:
    """Copy the campaign state and the scene as they are now."""
    with WORLD_LOCK, ARCHIVE_LOCK, ALIAS_LOCK:
        session = project.read(session_id)
        source = project.campaign_dir(session.world, session.campaign)
        checkpoint = Checkpoint(
            id=uuid4().hex, name=name, session=session.id, message_count=len(session.messages), date=session.date,
            created_at=datetime.now(UTC), kind=kind, scenes=sorted(path.stem for path in source.glob(f"{SCENES}/*.json")),
        )
        folder = source / CHECKPOINTS / checkpoint.id
        folder.mkdir(parents=True)
        try:
            for filename in (CAMPAIGN_FILE, WORLD_CARD, *WORLD_FILES):
                if (source / filename).is_file():
                    copy2(source / filename, folder / filename)
            for cards in (CHARACTERS, LOCATIONS):
                if (source / cards).is_dir():
                    copytree(source / cards, folder / cards, ignore=WITHOUT_PORTRAITS)
            write_atomically(project.root, folder / SCENE_FILE, session.model_dump_json(indent=2).encode("utf-8") + b"\n")
            # Written last so a partial checkpoint never appears in the list.
            write_checkpoint(project, folder, checkpoint)
        except Exception:
            rmtree(folder, ignore_errors=True)
            raise
    return checkpoint


def write_checkpoint(project: Project, folder: Path, checkpoint: Checkpoint) -> None:
    write_atomically(project.root, folder / CHECKPOINT_FILE, checkpoint.model_dump_json(indent=2).encode("utf-8") + b"\n")


def list_checkpoints(project: Project, campaign: Campaign) -> list[Checkpoint]:
    found = []
    for path in checkpoints_dir(project, campaign).glob(f"*/{CHECKPOINT_FILE}"):
        try:
            checkpoint = Checkpoint.model_validate_json(read_text(path))
        except (ValidationError, ProjectDataError):
            logger.warning("Ignoring the unreadable checkpoint in %s.", path.parent)
            continue
        if checkpoint.id == path.parent.name:
            found.append(checkpoint)
    return sorted(found, key=lambda checkpoint: checkpoint.created_at)


def find_checkpoint(project: Project, campaign: Campaign, checkpoint_id: Slug) -> Checkpoint:
    for checkpoint in list_checkpoints(project, campaign):
        if checkpoint.id == checkpoint_id:
            return checkpoint
    raise MissingFile("error.checkpoint.not_found")


def manual_checkpoint(project: Project, campaign: Campaign, checkpoint_id: Slug) -> Checkpoint:
    checkpoint = find_checkpoint(project, campaign, checkpoint_id)
    if checkpoint.kind != "manual":
        raise CheckpointError("error.checkpoint.auto_locked")
    return checkpoint


def rename_checkpoint(project: Project, campaign: Campaign, checkpoint_id: Slug, name: str) -> Checkpoint:
    checkpoint = manual_checkpoint(project, campaign, checkpoint_id)
    checkpoint.name = name
    write_checkpoint(project, checkpoints_dir(project, campaign) / checkpoint.id, checkpoint)
    return checkpoint


def delete_checkpoint(project: Project, campaign: Campaign, checkpoint_id: Slug) -> None:
    checkpoint = manual_checkpoint(project, campaign, checkpoint_id)
    rmtree(checkpoints_dir(project, campaign) / checkpoint.id)


def prune_autosaves(project: Project, campaign: Campaign) -> None:
    """Remove all but the most recent automatic saves."""
    autosaves = [checkpoint for checkpoint in list_checkpoints(project, campaign) if checkpoint.kind == "auto"]
    for checkpoint in autosaves[:-AUTOSAVES_KEPT]:
        rmtree(checkpoints_dir(project, campaign) / checkpoint.id, ignore_errors=True)


def remap_memories(archive: MemoryArchive, ids: dict[str, str]) -> None:
    archive.analyzed = {ids.get(scene, scene): count for scene, count in archive.analyzed.items()}
    for entry in archive.entries:
        entry.session = ids.get(entry.session, entry.session)


def remap_world(archive: WorldArchive, ids: dict[str, str]) -> None:
    archive.analyzed = {ids.get(scene, scene): count for scene, count in archive.analyzed.items()}
    for item in (*archive.events, *archive.facts):
        if item.evidence is not None:
            item.evidence.session = ids.get(item.evidence.session, item.evidence.session)


def write_json(project: Project, path: Path, model: BaseModel) -> None:
    write_atomically(project.root, path, model.model_dump_json(indent=2).encode("utf-8") + b"\n")


def copy_campaign_state(project: Project, source: Path, target: Path, ids: dict[str, str]) -> None:
    """Copy the campaign's world, its state and the NPC folders, pointing their scene references to the new scene ids."""
    for filename in (WORLD_CARD, WORLD_STATE_PAGE, ALIAS_FILE):
        if (source / filename).is_file():
            copy2(source / filename, target / filename)
    if (source / LOCATIONS).is_dir():
        copytree(source / LOCATIONS, target / LOCATIONS)
    if (source / WORLD_STATE_FILE).is_file():
        world = WorldArchive.model_validate_json(read_text(source / WORLD_STATE_FILE))
        remap_world(world, ids)
        write_json(project, target / WORLD_STATE_FILE, world)
    if (source / NPC_FOLDER).is_dir():
        copytree(source / NPC_FOLDER, target / NPC_FOLDER)
        for path in (target / NPC_FOLDER).glob(f"*/{MEMORY_FILE}"):
            memories = MemoryArchive.model_validate_json(read_text(path))
            remap_memories(memories, ids)
            write_json(project, path, memories)


def copy_portraits(origin: Path, target: Path) -> None:
    """Give the characters and locations of a loaded campaign the images they have in the campaign it comes from."""
    folders = [*(target / CHARACTERS).glob("*/"), *(target / LOCATIONS).rglob("*/")]
    for folder in sorted(folders):
        source = origin / folder.relative_to(target)
        if folder.name == GALLERY_FOLDER or folder.is_symlink():
            continue
        if (source / GALLERY_FOLDER).is_dir():
            copytree(source / GALLERY_FOLDER, folder / GALLERY_FOLDER, dirs_exist_ok=True)
        if (source / PORTRAITS_FILE).is_file():
            copy2(source / PORTRAITS_FILE, folder / PORTRAITS_FILE)


def loaded_name(project: Project, origin: Campaign) -> str:
    return numbered_name(origin.name, {campaign.name for campaign in project.campaigns()})


def numbered_name(name: str, taken: set[str]) -> str:
    """The name with the first free number, as in «Valdombra (2)»."""
    base = NUMBER_SUFFIX.sub("", name)
    number = 2
    while f"{base} ({number})" in taken:
        number += 1
    suffix = f" ({number})"
    return base[:80 - len(suffix)] + suffix


def load_checkpoint(
    project: Project, origin: Campaign, checkpoint_id: Slug, name: str | None = None,
) -> LoadedCampaign:
    """Continue from a checkpoint in a new campaign, leaving the origin campaign as it is."""
    checkpoint = find_checkpoint(project, origin, checkpoint_id)
    if name is not None:
        project.check_campaign_name(origin.world, name)
    source = checkpoints_dir(project, origin) / checkpoint.id
    saved_scene = Session.model_validate_json(read_text(source / SCENE_FILE))
    others = {}
    for scene_id in checkpoint.scenes:
        if scene_id != checkpoint.session:
            try:
                others[scene_id] = project.read(scene_id)
            except FileNotFoundError:
                logger.warning("Scene %s of checkpoint %s no longer exists.", scene_id, checkpoint.id)
    ids = {scene_id: uuid4().hex for scene_id in (checkpoint.session, *others)}

    saved_campaign = Campaign.model_validate_json(read_text(source / CAMPAIGN_FILE))
    campaign = saved_campaign.model_copy(update={
        "id": uuid4().hex, "name": name or loaded_name(project, origin), "created_at": datetime.now(UTC),
        "origin": CampaignOrigin(campaign=origin.id, checkpoint=checkpoint.id, name=checkpoint.name),
        "weather_seed": saved_campaign.weather_seed or saved_campaign.id,
    })
    resumed = saved_scene.model_copy(update={"closed": False, "updated_at": datetime.now(UTC)})
    if resumed.weather is None and resumed.date and resumed.started_on:
        resumed.weather = campaign.weather(resumed.date)
    target = project.campaign_dir(campaign.world, campaign.id)
    try:
        target.mkdir(parents=True)
        copy_campaign_state(project, source, target, ids)
        copy_portraits(project.campaign_dir(origin.world, origin.id), target)
        # A save from before the campaigns had their own world takes it from the world.
        project.copy_world(campaign)
        for scene_id, scene in (*others.items(), (checkpoint.session, resumed)):
            scene.id, scene.campaign = ids[scene_id], campaign.id
            project.save(scene)
        # Saved last: the campaign appears in the list only once complete.
        project.save_campaign(campaign)
    except BaseException:
        rmtree(target, ignore_errors=True)
        raise
    return LoadedCampaign(campaign=campaign, session=resumed)

def checkpoints_router(project: Project) -> APIRouter:
    router = APIRouter()

    @router.get("/api/campaigns/{campaign_id}/checkpoints")
    def get_checkpoints(campaign_id: Slug) -> list[Checkpoint]:
        return list_checkpoints(project, project.campaign(campaign_id))

    @router.post("/api/sessions/{session_id}/checkpoints", status_code=status.HTTP_201_CREATED)
    def save_session(session_id: Slug, request: CheckpointRequest) -> Checkpoint:
        with whole_campaign(project.read(session_id).campaign):
            return save_checkpoint(project, session_id, "manual", request.name)

    @router.put("/api/campaigns/{campaign_id}/checkpoints/{checkpoint_id}")
    def rename(campaign_id: Slug, checkpoint_id: Slug, request: CheckpointRequest) -> Checkpoint:
        return rename_checkpoint(project, project.campaign(campaign_id), checkpoint_id, request.name)

    @router.delete("/api/campaigns/{campaign_id}/checkpoints/{checkpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete(campaign_id: Slug, checkpoint_id: Slug) -> None:
        delete_checkpoint(project, project.campaign(campaign_id), checkpoint_id)

    @router.get("/api/campaigns/{campaign_id}/loaded-name")
    def default_loaded_name(campaign_id: Slug) -> CampaignNameView:
        """The name a load gives the new campaign when the player does not choose one."""
        return CampaignNameView(name=loaded_name(project, project.campaign(campaign_id)))

    @router.post("/api/campaigns/{campaign_id}/checkpoints/{checkpoint_id}/load", status_code=status.HTTP_201_CREATED)
    def load(campaign_id: Slug, checkpoint_id: Slug, request: LoadRequest) -> LoadedCampaign:
        origin = project.campaign(campaign_id)
        with whole_campaign(origin.id):
            return load_checkpoint(project, origin, checkpoint_id, request.name)

    return router
