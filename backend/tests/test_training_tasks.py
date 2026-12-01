import json

import pytest

from app.llm.memory_log import memory_log_path
from app.llm.provider import Settings
from app.memories.archive import save_archive
from app.memories.models import MemoryArchive, MemoryEntry
from app.memories.profiles import ProfileReview, profiles_router
from app.training.collection import training_dir
from app.training.export import export
from app.world.state import WorldReview, world_router
from tests.conftest import JsonProvider


WORLD_REPLY = {
    "eventi": [{
        "message_number": 3, "citazione": "Lia ti porge una mappa del canale",
        "testo": "Lia ha dato al viandante una mappa del canale.", "noto_a": "presenti",
    }],
    "personaggi": [], "luoghi": [],
}


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def settings_for(project, collecting):
    return Settings.read(project.settings_path).model_copy(update={"memory_data_collection": collecting})


def endpoint(router, method, suffix):
    return next(
        route.endpoint for route in router.routes
        if method in route.methods and route.path == router.prefix + suffix
    )


@pytest.fixture
def scene(make_scene):
    return make_scene([("Saluto Lia.", "Lia ti porge una mappa del canale.")])


@pytest.mark.parametrize("collecting", [True, False])
def test_the_world_analysis_and_its_review_join_the_training_data(project, scene, collecting):
    settings = settings_for(project, collecting)
    router = world_router(project, lambda: settings, lambda _profile: JsonProvider(WORLD_REPLY))
    state = endpoint(router, "POST", "/analyze")(scene.id)
    event = state.events[0]
    endpoint(router, "PUT", "/events/{event_id}")(scene.id, event.id, WorldReview(status="approved"))
    attempts = records(training_dir(project) / "proposals.jsonl")
    reviews = records(training_dir(project) / "reviews.jsonl")
    if not collecting:
        assert attempts == [] and reviews == []
        return
    assert [record["task"] for record in attempts] == ["world"]
    assert attempts[0]["prompt"][0]["role"] == "system" and attempts[0]["instructions_hash"]
    assert attempts[0]["proposals"][0]["id"] == event.id
    assert [(review["task"], review["id"], review["decision"]) for review in reviews] == [
        ("world", event.id, "approved"),
    ]
    log = records(memory_log_path(project))
    assert log and all("prompt" not in record for record in log)


def test_a_profile_review_joins_the_training_data(project, scene):
    archive = MemoryArchive(entries=[MemoryEntry(
        id="m1", session=scene.id, message_numbers=[3], status="approved", text="Lia ha dato una mappa al viandante",
        source="vissuto in prima persona", evidence=[],
    )])
    save_archive(project, scene, archive)
    settings = settings_for(project, True)
    provider = JsonProvider({"proposte": [{
        "sezione": "rapporto", "persona": "Viandante", "testo": "Lia si fida del viandante e vuole aiutarlo.",
        "ricordi": [1],
    }]})
    router = profiles_router(project, lambda: settings, lambda _profile: provider)
    version = endpoint(router, "POST", "/analyze")(scene.id).profile[0]
    endpoint(router, "PUT", "/{version_id}")(scene.id, version.id, ProfileReview(status="dismissed"))
    attempts = records(training_dir(project) / "proposals.jsonl")
    reviews = records(training_dir(project) / "reviews.jsonl")
    assert attempts[0]["task"] == "profile" and attempts[0]["proposals"][0]["id"] == version.id
    assert [(review["task"], review["id"], review["decision"]) for review in reviews] == [
        ("profile", version.id, "dismissed"),
    ]


def test_the_export_leaves_out_the_other_tasks(project):
    path = training_dir(project) / "proposals.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "time": "2026-12-01T10:00:00+00:00", "task": "profile", "session": "s", "model": "m",
        "prompt": [{"role": "system", "content": "x"}], "response": "{}", "proposals": [],
    }) + "\n", encoding="utf-8")
    counts = export(project.root)
    assert counts["left out: profile attempts, not exported yet"] == 1 and counts["used"] == 0
