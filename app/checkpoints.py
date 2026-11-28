"""Saves of a campaign at a point of a scene, called checkpoints in the code, and loading one into a new campaign."""

import logging
import re
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from shutil import copy2, copytree, rmtree
from typing import Annotated, Callable, Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, status
from pydantic import AwareDatetime, BaseModel, NonNegativeInt, StringConstraints, ValidationError

from app.aliases import ALIAS_FILE, ALIAS_LOCK
from app.memories import ARCHIVE_LOCK, MemoryArchive
from app.memories import RUNNING_ANALYSES as MEMORY_ANALYSES
from app.storage import (
    CAMPAIGN_FILE,
    CAST,
    Campaign,
    CampaignOrigin,
    Project,
    ProjectDataError,
    Session,
    Slug,
    StoryDate,
    read_text,
    write_atomically,
)
from app.world import RUNNING_ANALYSES as WORLD_ANALYSES
from app.world import WORLD_LOCK, WorldArchive

CHECKPOINTS = "checkpoint"
CHECKPOINT_FILE = "checkpoint.json"
SCENE_FILE = "scena.json"
WORLD_FILES = ("stato.json", "stato.md", ALIAS_FILE)
NPC_FOLDER = CAST["characters"][0]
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


class LoadedCampaign(BaseModel):
    """The new campaign that continues from a checkpoint, and its scene to open."""

    campaign: Campaign
    session: Session


class CheckpointError(ValueError):
    pass


def checkpoints_dir(project: Project, campaign: Campaign) -> Path:
    return project.campaign_dir(campaign.world, campaign.id) / CHECKPOINTS


def save_checkpoint(project: Project, session_id: Slug, kind: Literal["manual", "auto"], name: str) -> Checkpoint:
    """Copy the campaign state and the scene as they are now."""
    with WORLD_LOCK, ARCHIVE_LOCK, ALIAS_LOCK:
        session = project.read(session_id)
        source = project.campaign_dir(session.world, session.campaign)
        checkpoint = Checkpoint(
            id=uuid4().hex, name=name, session=session.id, message_count=len(session.messages), date=session.date,
            created_at=datetime.now(UTC), kind=kind, scenes=sorted(path.stem for path in source.glob("scene/*.json")),
        )
        folder = source / CHECKPOINTS / checkpoint.id
        folder.mkdir(parents=True)
        for filename in (CAMPAIGN_FILE, *WORLD_FILES):
            if (source / filename).is_file():
                copy2(source / filename, folder / filename)
        if (source / NPC_FOLDER).is_dir():
            copytree(source / NPC_FOLDER, folder / NPC_FOLDER)
        write_atomically(project.root, folder / SCENE_FILE, session.model_dump_json(indent=2).encode("utf-8") + b"\n")
        # Written last: a folder without it is an interrupted checkpoint and stays out of the list.
        write_checkpoint(project, folder, checkpoint)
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
    raise FileNotFoundError("Salvataggio non trovato.")


def manual_checkpoint(project: Project, campaign: Campaign, checkpoint_id: Slug) -> Checkpoint:
    checkpoint = find_checkpoint(project, campaign, checkpoint_id)
    if checkpoint.kind != "manual":
        raise CheckpointError("I salvataggi automatici non si rinominano e non si eliminano.")
    return checkpoint


def rename_checkpoint(project: Project, campaign: Campaign, checkpoint_id: Slug, name: str) -> Checkpoint:
    checkpoint = manual_checkpoint(project, campaign, checkpoint_id)
    checkpoint.name = name
    write_checkpoint(project, checkpoints_dir(project, campaign) / checkpoint.id, checkpoint)
    return checkpoint


def delete_checkpoint(project: Project, campaign: Campaign, checkpoint_id: Slug) -> None:
    checkpoint = manual_checkpoint(project, campaign, checkpoint_id)
    rmtree(checkpoints_dir(project, campaign) / checkpoint.id)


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
    """Copy world state and NPC folders, pointing their scene references to the new scene ids."""
    for filename in ("stato.md", ALIAS_FILE):
        if (source / filename).is_file():
            copy2(source / filename, target / filename)
    if (source / "stato.json").is_file():
        world = WorldArchive.model_validate_json(read_text(source / "stato.json"))
        remap_world(world, ids)
        write_json(project, target / "stato.json", world)
    if (source / NPC_FOLDER).is_dir():
        copytree(source / NPC_FOLDER, target / NPC_FOLDER)
        for path in (target / NPC_FOLDER).glob("*/memorie.json"):
            memories = MemoryArchive.model_validate_json(read_text(path))
            remap_memories(memories, ids)
            write_json(project, path, memories)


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


def load_checkpoint(project: Project, origin: Campaign, checkpoint_id: Slug) -> LoadedCampaign:
    """Continue from a checkpoint in a new campaign, leaving the origin campaign as it is."""
    checkpoint = find_checkpoint(project, origin, checkpoint_id)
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
        "id": uuid4().hex, "name": loaded_name(project, origin), "created_at": datetime.now(UTC),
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
        for scene_id, scene in (*others.items(), (checkpoint.session, resumed)):
            scene.id, scene.campaign = ids[scene_id], campaign.id
            project.save(scene)
        # Saved last: the campaign appears in the list only once complete.
        project.save_campaign(campaign)
    except BaseException:
        rmtree(target, ignore_errors=True)
        raise
    return LoadedCampaign(campaign=campaign, session=resumed)

SceneClaim = Callable[[Slug, str], AbstractContextManager[None]]


def checkpoints_router(project: Project, scene_turn: SceneClaim) -> APIRouter:
    router = APIRouter()

    @contextmanager
    def idle_scene(session_id: Slug) -> Iterator[None]:
        with scene_turn(session_id, "La scena ha un turno in corso: riprova quando finisce."):
            if session_id in MEMORY_ANALYSES or session_id in WORLD_ANALYSES:
                raise HTTPException(status_code=409, detail="È in corso un'analisi della scena: riprova quando finisce.")
            yield

    @router.get("/api/campaigns/{campaign_id}/checkpoints")
    def get_checkpoints(campaign_id: Slug) -> list[Checkpoint]:
        return list_checkpoints(project, project.campaign(campaign_id))

    @router.post("/api/sessions/{session_id}/checkpoints", status_code=status.HTTP_201_CREATED)
    def save_session(session_id: Slug, request: CheckpointRequest) -> Checkpoint:
        with idle_scene(session_id):
            return save_checkpoint(project, session_id, "manual", request.name)

    @router.put("/api/campaigns/{campaign_id}/checkpoints/{checkpoint_id}")
    def rename(campaign_id: Slug, checkpoint_id: Slug, request: CheckpointRequest) -> Checkpoint:
        return rename_checkpoint(project, project.campaign(campaign_id), checkpoint_id, request.name)

    @router.delete("/api/campaigns/{campaign_id}/checkpoints/{checkpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete(campaign_id: Slug, checkpoint_id: Slug) -> None:
        delete_checkpoint(project, project.campaign(campaign_id), checkpoint_id)

    @router.post("/api/campaigns/{campaign_id}/checkpoints/{checkpoint_id}/load", status_code=status.HTTP_201_CREATED)
    def load(campaign_id: Slug, checkpoint_id: Slug) -> LoadedCampaign:
        origin = project.campaign(campaign_id)
        with idle_scene(find_checkpoint(project, origin, checkpoint_id).session):
            return load_checkpoint(project, origin, checkpoint_id)

    return router
