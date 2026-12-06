"""Move an unfinished scene and its automatic saves out of the campaign, or start its analyses over."""

from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel

from app.campaign.checkpoints import CHECKPOINTS, checkpoints_dir, list_checkpoints, write_json
from app.core.models import SceneClosed, Session, Slug
from app.core.storage import Project, write_atomically
from app.core.tasks import whole_campaign
from app.i18n import AppError
from app.memories.archive import ARCHIVE_LOCK, MEMORY_FILE, memory_dir, read_scene_archive
from app.world.state import WORLD_LOCK, WORLD_STATE_FILE, read_scene_world


def archive_updates(project: Project, scene: Session) -> Iterator[tuple[Path, BaseModel]]:
    """Remove unreviewed transcript proposals while preserving approved continuity."""
    world = read_scene_world(project, scene)
    changed = world.analyzed.pop(scene.id, None) is not None
    for proposals in (world.events, world.facts):
        kept = [proposal for proposal in proposals if not (
            proposal.status == "pending" and proposal.evidence and proposal.evidence.session == scene.id
        )]
        if len(proposals) != len(kept):
            proposals[:] = kept
            changed = True
    if changed:
        yield project.campaign_dir(scene.world, scene.campaign) / WORLD_STATE_FILE, world

    for character in scene.characters:
        archive = read_scene_archive(project, scene, character)
        analyzed = archive.analyzed.pop(scene.id, None)
        kept = [entry for entry in archive.entries if not (
            entry.session == scene.id and entry.origin == "scene" and entry.status == "pending"
        )]
        if analyzed is not None or len(archive.entries) != len(kept):
            archive.entries = kept
            yield memory_dir(project, scene.cards, character) / MEMORY_FILE, archive


def approved_from_scene(project: Project, scene: Session) -> bool:
    """Whether a memory or world proposal drawn from the scene's transcript has already been approved."""
    world = read_scene_world(project, scene)
    if any(
        proposal.status == "approved" and proposal.evidence and proposal.evidence.session == scene.id
        for proposal in (*world.events, *world.facts)
    ):
        return True
    return any(
        entry.session == scene.id and entry.origin == "scene" and entry.status == "approved"
        for character in scene.characters for entry in read_scene_archive(project, scene, character).entries
    )


def reset_scene_analyses(project: Project, scene_id: Slug) -> None:
    """Drop the pending memory and world proposals of the scene and analyze it again from its start.

    Refused once one of them is approved: analyzing again would propose it a second time.
    """
    campaign_id = project.read(scene_id).campaign
    with whole_campaign(campaign_id), WORLD_LOCK, ARCHIVE_LOCK:
        scene = project.read(scene_id)
        if approved_from_scene(project, scene):
            raise AppError("error.scene.analyses_approved", status_code=409)
        for path, archive in archive_updates(project, scene):
            write_json(project, path, archive)


def trash_open_scene(project: Project, scene_id: Slug) -> Path:
    """Discard an open scene, leaving the campaign date and manual saves in place."""
    campaign_id = project.read(scene_id).campaign
    with whole_campaign(campaign_id), WORLD_LOCK, ARCHIVE_LOCK:
        scene = project.read(scene_id)
        if scene.closed:
            raise SceneClosed("error.scene.remove_closed")
        campaign = project.campaign(campaign_id)
        checkpoints = checkpoints_dir(project, campaign)
        autosaves = [checkpoints / saved.id for saved in list_checkpoints(project, campaign)
                     if saved.kind == "auto" and saved.session == scene.id]
        archives = list(archive_updates(project, scene))
        target = project.root / ".trash" / "scenes" / scene.world / campaign.id / scene.id
        if not target.parent.resolve().is_relative_to(project.root):
            raise OSError("The scene trash directory is outside the project.")
        try:
            target.mkdir(parents=True)
        except FileExistsError:
            target = target.with_name(f"{scene.id}-{uuid4().hex}")
            target.mkdir()

        with ExitStack() as rollback:
            rollback.callback(target.rmdir)
            if autosaves:
                backup = target / CHECKPOINTS
                backup.mkdir()
                rollback.callback(backup.rmdir)
                for source in autosaves:
                    destination = backup / source.name
                    source.rename(destination)
                    rollback.callback(destination.rename, source)

            for path, archive in archives:
                rollback.callback(write_atomically, project.root, path, path.read_bytes())
                write_json(project, path, archive)

            source = project.scene_path(scene)
            source.rename(target / source.name)
            rollback.pop_all()
        return target
