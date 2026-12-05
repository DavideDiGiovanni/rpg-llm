import pytest

import app.world.state as world
from app.campaign.checkpoints import (
    CheckpointError,
    CheckpointRequest,
    checkpoints_router,
    delete_checkpoint,
    list_checkpoints,
    load_checkpoint,
    rename_checkpoint,
    save_checkpoint,
)
from app.campaign.routes import EndSceneProgress
from app.core.models import (
    Campaign,
    CampaignChange,
    CampaignRequest,
    Message,
    SceneSelection,
    Session,
    TimeAdvance,
)
from app.core.story_time import StoryDate
from app.core.tasks import CLAIMS
from app.i18n import AppError
from app.main import create_app
from app.memories.archive import ARCHIVE_LOCK, read_scene_archive, save_archive
from app.memories.models import MemoryEntry, MemoryEvidence
from tests.conftest import all_routes


pytestmark = pytest.mark.usefixtures("italian")
TURNS = [
    ("Saluto Lia.", "*Lia osserva il ponte.* «Buongiorno, viandante» *dice Lia.*"),
    ("Le chiedo di Berto.", "«Berto è partito all'alba» *risponde Lia.*"),
]


def routes(project, provider=None):
    app = create_app(project.root, lambda _profile: provider)
    return {
        (next(iter(route.methods)), route.path): route.endpoint for route in all_routes(app) if hasattr(route, "methods")
    }


def test_failed_checkpoint_removes_its_incomplete_folder(project, campaign, make_scene, monkeypatch):
    scene = make_scene([])

    def fail_write(_project, _folder, _checkpoint):
        raise OSError("could not finish the checkpoint")

    monkeypatch.setattr("app.campaign.checkpoints.write_checkpoint", fail_write)
    with pytest.raises(OSError):
        save_checkpoint(project, scene.id, "auto", "Fine scena")
    folder = project.campaign_dir(campaign.world, campaign.id) / "checkpoints"
    assert list(folder.iterdir()) == []


def remember(project, scene, identifier, message_number):
    with ARCHIVE_LOCK:
        archive = read_scene_archive(project, scene)
        archive.entries.append(MemoryEntry(
            id=identifier, text=f"Ricordo {identifier} del viandante", source="vissuto in prima persona",
            session=scene.id, message_numbers=[message_number],
            evidence=[MemoryEvidence(message_number=message_number, quote="Lia osserva il ponte")],
            status="approved",
        ))
        archive.analyzed[scene.id] = message_number
        save_archive(project, scene.cards, scene.character, archive)


def record_event(project, scene, identifier, message_number):
    archive = world.read_scene_world(project, scene)
    archive.events.append(world.WorldEvent(
        id=identifier, text=f"Evento {identifier}", known_by="public", status="approved",
        evidence=world.WorldEvidence(session=scene.id, message_number=message_number, quote="Lia osserva il ponte"),
    ))
    archive.analyzed[scene.id] = message_number
    world.save_world(project, scene.cards, archive)


def test_checkpoint_copies_the_campaign_state(project, make_scene):
    scene = make_scene(TURNS[:1])
    remember(project, scene, "saluto", 2)
    checkpoint = save_checkpoint(project, scene.id, "manual", "Dopo il saluto")
    # The opening of Valdombra is the first message.
    assert checkpoint.message_count == 3 and checkpoint.scenes == [scene.id]
    assert list_checkpoints(project, project.campaign(scene.campaign)) == [checkpoint]
    folder = project.campaign_dir(scene.world, scene.campaign) / "checkpoints" / checkpoint.id
    assert {path.name for path in folder.iterdir()} == {
        "campaign.json", "world.md", "characters", "locations", "scene.json", "checkpoint.json",
    }
    assert (folder / "characters" / "lia" / "memories.json").is_file()


def test_load_continues_from_the_checkpoint_in_a_new_campaign(project, campaign, make_scene):
    earlier = make_scene([])
    scene = make_scene(TURNS[:1])
    remember(project, scene, "saluto", 2)
    record_event(project, scene, "arrivo", 2)
    checkpoint = save_checkpoint(project, scene.id, "manual", "Dopo il saluto")
    scene.messages += [Message(role="user", content=TURNS[1][0]), Message(role="assistant", content=TURNS[1][1])]
    project.save(scene)
    remember(project, scene, "berto", 4)
    record_event(project, scene, "partenza", 4)
    later = make_scene([])

    loaded = load_checkpoint(project, campaign, checkpoint.id)

    new_campaign, resumed = loaded.campaign, loaded.session
    assert new_campaign.id != campaign.id and new_campaign.name == "Prova (2)"
    assert (new_campaign.origin.campaign, new_campaign.origin.checkpoint, new_campaign.origin.name) == (
        campaign.id, checkpoint.id, "Dopo il saluto",
    )
    assert project.read(resumed.id) == resumed
    assert resumed.id != scene.id and resumed.campaign == new_campaign.id
    assert resumed.messages == project.read(scene.id).messages[:3]
    loaded_scenes = {summary.id for summary in project.summaries() if summary.campaign == new_campaign.id}
    assert len(loaded_scenes) == 2 and resumed.id in loaded_scenes
    assert not {earlier.id, later.id} & loaded_scenes

    archive = read_scene_archive(project, resumed)
    assert [entry.id for entry in archive.entries] == ["saluto"]
    assert archive.entries[0].session == resumed.id
    assert archive.analyzed == {resumed.id: 2}
    state = world.read_scene_world(project, resumed)
    assert [event.id for event in state.events] == ["arrivo"]
    assert state.events[0].evidence.session == resumed.id and state.analyzed == {resumed.id: 2}

    original = read_scene_archive(project, project.read(scene.id))
    assert [entry.id for entry in original.entries] == ["saluto", "berto"]
    assert len(project.read(scene.id).messages) == 5


def test_loaded_campaigns_take_the_first_free_number(project, campaign, make_scene):
    scene = make_scene([])
    checkpoint = save_checkpoint(project, scene.id, "manual", "Inizio")
    second = load_checkpoint(project, campaign, checkpoint.id)
    assert load_checkpoint(project, campaign, checkpoint.id).campaign.name == "Prova (3)"
    again = save_checkpoint(project, second.session.id, "manual", "Copia")
    assert load_checkpoint(project, second.campaign, again.id).campaign.name == "Prova (4)"


def test_a_loaded_campaign_takes_the_chosen_name(project, campaign, make_scene):
    scene = make_scene([])
    checkpoint = save_checkpoint(project, scene.id, "manual", "Inizio")
    endpoints = routes(project)
    assert endpoints["GET", "/api/campaigns/{campaign_id}/loaded-name"](campaign.id).name == "Prova (2)"

    assert load_checkpoint(project, campaign, checkpoint.id, "Il ritorno").campaign.name == "Il ritorno"
    with pytest.raises(AppError) as error:
        load_checkpoint(project, campaign, checkpoint.id, "il ritorno")
    assert error.value.key == "error.campaign.name_taken"


def test_a_campaign_is_edited_and_steered(project, campaign, make_scene):
    endpoints = routes(project)
    change = endpoints["PUT", "/api/campaigns/{campaign_id}"]
    changed = change(campaign.id, CampaignChange(name="La congiura", direction="Il re è stato avvelenato."))
    assert (changed.name, changed.direction) == ("La congiura", "Il re è stato avvelenato.")
    assert project.campaign(campaign.id).name == "La congiura"
    scene = make_scene([])
    assert "# Trama e direzione della campagna\n" in project.prompt(project.read(scene.id), "it")
    assert "Il re è stato avvelenato." in project.prompt(project.read(scene.id), "it")

    project.create_campaign(CampaignRequest(name="Altra", world=campaign.world))
    with pytest.raises(AppError) as error:
        change(campaign.id, CampaignChange(name="Altra", direction=""))
    assert error.value.key == "error.campaign.name_taken"

    change(campaign.id, CampaignChange(name="La congiura", direction=""))
    assert "# Trama e direzione della campagna\n" not in project.prompt(project.read(scene.id), "it")


def test_load_reopens_a_closed_scene(project, campaign, make_scene):
    scene = make_scene(TURNS)
    checkpoint = save_checkpoint(project, scene.id, "auto", "Fine scena")
    project.end_scene(scene.id, TimeAdvance(kind="giorni", days=2, moment="sera"))
    resumed = load_checkpoint(project, campaign, checkpoint.id).session
    assert not resumed.closed and resumed.date == StoryDate(day=1, moment="mattina")
    assert project.campaign(resumed.campaign).date == StoryDate(day=1, moment="mattina")


def test_only_manual_checkpoints_are_renamed_or_deleted(project, campaign, make_scene):
    scene = make_scene([])
    manual = save_checkpoint(project, scene.id, "manual", "Prima")
    automatic = save_checkpoint(project, scene.id, "auto", "Inizio scena")
    assert rename_checkpoint(project, campaign, manual.id, "Seconda").name == "Seconda"
    with pytest.raises(CheckpointError):
        rename_checkpoint(project, campaign, automatic.id, "Altro")
    with pytest.raises(CheckpointError):
        delete_checkpoint(project, campaign, automatic.id)
    delete_checkpoint(project, campaign, manual.id)
    assert [checkpoint.name for checkpoint in list_checkpoints(project, campaign)] == ["Inizio scena"]


def test_scene_flow_saves_automatic_checkpoints(project, campaign):
    class Narrator:
        def chat(self, _messages):
            return "*Lia osserva il ponte.*"

    endpoints = routes(project, Narrator())
    scene = endpoints["POST", "/api/sessions"](SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))
    scene.messages += [Message(role="user", content=TURNS[0][0]), Message(role="assistant", content=TURNS[0][1])]
    project.save(scene)
    endpoints["POST", "/api/sessions/{session_id}/end"](scene.id, EndSceneProgress(kind="giorni", days=1, moment="alba"))

    saved = list_checkpoints(project, campaign)
    assert [(checkpoint.name, checkpoint.message_count) for checkpoint in saved] == [
        ("Inizio scena", 1), ("Fine scena", 3),
    ]
    assert all(checkpoint.kind == "auto" for checkpoint in saved)
    folder = project.campaign_dir(campaign.world, campaign.id) / "checkpoints" / saved[1].id
    assert not Session.model_validate_json((folder / "scene.json").read_text()).closed
    assert Campaign.model_validate_json((folder / "campaign.json").read_text()).date == StoryDate()


def test_only_the_last_two_autosaves_are_kept(project, campaign):
    class Narrator:
        def chat(self, _messages):
            return "*Lia osserva il ponte.*"

    endpoints = routes(project, Narrator())
    selection = SceneSelection(campaign=campaign.id, location="valdombra", character="lia")
    first = endpoints["POST", "/api/sessions"](selection)
    manual = save_checkpoint(project, first.id, "manual", "Prima del ponte")
    endpoints["POST", "/api/sessions/{session_id}/end"](first.id, EndSceneProgress(kind="giorni", days=1, moment="alba"))
    second = endpoints["POST", "/api/sessions"](selection)

    saved = list_checkpoints(project, campaign)
    assert [(checkpoint.name, checkpoint.session) for checkpoint in saved] == [
        (manual.name, first.id), ("Fine scena", first.id), ("Inizio scena", second.id),
    ]
    assert len(list((project.campaign_dir(campaign.world, campaign.id) / "checkpoints").iterdir())) == 3


def test_busy_campaign_refuses_checkpoints(project, make_scene):
    scene = make_scene([])
    save_session = next(
        route.endpoint for route in checkpoints_router(project).routes
        if route.path == "/api/sessions/{session_id}/checkpoints"
    )
    claim = CLAIMS.claim(("memory-analysis", scene.id), scene.campaign, "error.memories.analysis_running")
    with claim, pytest.raises(AppError) as error:
        save_session(scene.id, CheckpointRequest(name="Ora"))
    assert error.value.status_code == 409
