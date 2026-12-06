from pathlib import Path

import pytest

from app.campaign.checkpoints import SCENE_FILE, list_checkpoints, save_checkpoint
from app.campaign.scene_removal import reset_scene_analyses
from app.core.models import MissingFile, SceneClosed, SceneSelection, TimeAdvance
from app.i18n import AppError
from app.main import create_app
from app.memories.archive import read_scene_archive, save_archive
from app.memories.models import MemoryEntry, MemoryEvidence
from app.world.state import WorldEvent, WorldEvidence, read_scene_world, save_world
from tests.conftest import all_routes


def remove_endpoint(project):
    app = create_app(project.root)
    return next(route.endpoint for route in all_routes(app) if route.path == "/api/sessions/{session_id}"
                and "DELETE" in route.methods)


def record_entries(project, scene, status):
    number = len(scene.messages)
    quote = "Lia guarda la mappa."
    archive = read_scene_archive(project, scene)
    archive.analyzed[scene.id] = number
    archive.entries.append(MemoryEntry(
        id=f"memory-{status}-{scene.id}", text="Lia guarda la mappa.", source="vissuto in prima persona",
        session=scene.id, message_numbers=[number], evidence=[MemoryEvidence(message_number=number, quote=quote)],
        status=status,
    ))
    save_archive(project, scene.cards, scene.character, archive)
    world = read_scene_world(project, scene)
    world.analyzed[scene.id] = number
    world.events.append(WorldEvent(
        id=f"event-{status}-{scene.id}", text="Lia guarda la mappa.", known_by="present",
        evidence=WorldEvidence(session=scene.id, message_number=number, quote=quote), status=status,
    ))
    save_world(project, scene.cards, world)


def test_removing_an_open_scene_keeps_approved_state_and_manual_saves(project, campaign, make_scene):
    other = make_scene([("Mostro la mappa a Lia.", "Lia guarda la mappa.")])
    scene = make_scene([("Le mostro l'altra mappa.", "Lia guarda la mappa.")])
    other = project.read(other.id)
    record_entries(project, other, "pending")
    record_entries(project, scene, "pending")
    record_entries(project, scene, "approved")
    unrelated = save_checkpoint(project, other.id, "auto", "Altro inizio")
    autosave = save_checkpoint(project, scene.id, "auto", "Inizio scena")
    manual = save_checkpoint(project, scene.id, "manual", "La mappa")
    active_date = project.campaign(campaign.id).date
    scene_file = project.scene_path(scene)

    remove_endpoint(project)(scene.id)

    with pytest.raises(MissingFile):
        project.read(scene.id)
    assert project.read(other.id) == other
    assert project.campaign(campaign.id).date == active_date
    assert list_checkpoints(project, campaign) == [unrelated, manual]
    trash = project.root / ".trash" / "scenes" / scene.world / campaign.id / scene.id
    assert (trash / scene_file.name).is_file()
    assert (trash / "checkpoints" / autosave.id / SCENE_FILE).is_file()
    archive = read_scene_archive(project, other)
    world = read_scene_world(project, other)
    assert scene.id not in archive.analyzed and scene.id not in world.analyzed
    assert [(entry.session, entry.status) for entry in archive.entries] == [
        (other.id, "pending"), (scene.id, "approved"),
    ]
    assert [(event.evidence.session, event.status) for event in world.events] == [
        (other.id, "pending"), (scene.id, "approved"),
    ]
    replacement = project.create(SceneSelection(campaign=campaign.id, location=scene.location))
    assert replacement.date == active_date


def test_closed_scene_cannot_be_removed(project, make_scene):
    scene = make_scene([])
    closed, _campaign = project.end_scene(scene.id, TimeAdvance(kind="giorni"))

    with pytest.raises(SceneClosed) as error:
        remove_endpoint(project)(scene.id)

    assert error.value.status_code == 409
    assert project.read(scene.id) == closed


def test_failed_scene_move_restores_autosave_and_pending_proposals(project, campaign, make_scene, monkeypatch):
    scene = make_scene([("Mostro la mappa a Lia.", "Lia guarda la mappa.")])
    record_entries(project, scene, "pending")
    autosave = save_checkpoint(project, scene.id, "auto", "Inizio scena")
    source = project.scene_path(scene)
    rename = Path.rename

    def fail_scene_move(path, target):
        if path == source:
            raise OSError("cannot move scene")
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", fail_scene_move)
    with pytest.raises(OSError, match="cannot move scene"):
        remove_endpoint(project)(scene.id)

    assert project.read(scene.id) == scene
    assert list_checkpoints(project, campaign) == [autosave]
    assert [entry.status for entry in read_scene_archive(project, scene).entries] == ["pending"]
    assert [event.status for event in read_scene_world(project, scene).events] == ["pending"]


def test_the_analyses_of_a_scene_start_over_until_a_proposal_is_approved(project, make_scene):
    other = make_scene([("Mostro la mappa a Lia.", "Lia guarda la mappa.")])
    scene = make_scene([("Le mostro l'altra mappa.", "Lia guarda la mappa.")])
    other = project.read(other.id)
    record_entries(project, other, "pending")
    record_entries(project, scene, "pending")

    reset_scene_analyses(project, scene.id)

    archive = read_scene_archive(project, scene)
    world = read_scene_world(project, scene)
    assert scene.id not in archive.analyzed and scene.id not in world.analyzed
    assert [entry.session for entry in archive.entries] == [other.id]
    assert [event.evidence.session for event in world.events] == [other.id]

    record_entries(project, scene, "approved")
    with pytest.raises(AppError) as error:
        reset_scene_analyses(project, scene.id)
    assert error.value.key == "error.scene.analyses_approved"


def test_the_reset_route_answers_with_the_scene(project, make_scene):
    scene = make_scene([("Le mostro la mappa.", "Lia guarda la mappa.")])
    record_entries(project, scene, "pending")
    app = create_app(project.root)
    reset = next(route.endpoint for route in all_routes(app) if route.path == "/api/sessions/{session_id}/analyses/reset")

    assert reset(scene.id).id == scene.id
