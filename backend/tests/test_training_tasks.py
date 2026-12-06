import json

import pytest

from app.llm.memory_log import memory_log_path
from app.llm.provider import Settings
from app.memories.archive import read_scene_archive, save_archive
from app.memories.models import MemoryArchive, MemoryEntry
from app.memories.now import undo_change
from app.memories.profiles import ProfileReview, profiles_router
from app.training.collection import training_dir
from app.training.export import export
from app.world.editor import WorldCards
from app.world.state import WorldReview, world_router
from tests.conftest import JsonProvider


WORLD_REPLY = {
    "events": [{
        "message_number": 3, "quote": "Lia ti porge una mappa del canale",
        "text": "Lia ha dato al viandante una mappa del canale.", "known_by": "present",
    }],
    "characters": [], "locations": [],
}

NOW = {
    "pending": [], "goals": [], "commitments": [], "mood": "", "condition": "", "tensions": [], "closed": [],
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
    save_archive(project, scene.cards, scene.character, archive)
    settings = settings_for(project, True)
    provider = JsonProvider({"now": NOW, "proposals": [{
        "section": "relationship", "person": "Viandante", "bond": "", "text": "Lia si fida del viandante e vuole aiutarlo.",
        "memories": [1],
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


def exported(project, name="sft.jsonl"):
    return records(training_dir(project) / "export" / name)


def chosen(example):
    return json.loads(example["messages"][-1]["content"])


def test_the_export_rebuilds_the_world_reply_from_the_reviews(project, scene):
    settings = settings_for(project, True)
    router = world_router(project, lambda: settings, lambda _profile: JsonProvider(WORLD_REPLY))
    event = endpoint(router, "POST", "/analyze")(scene.id).events[0]
    assert export(project.root)["left out: world: pending decisions"] == 1
    endpoint(router, "PUT", "/events/{event_id}")(scene.id, event.id, WorldReview(status="approved"))
    counts = export(project.root)
    assert (counts["used: world"], counts["preference pairs"]) == (1, 0)
    example, = exported(project)
    assert example["task"] == "world" and chosen(example) == WORLD_REPLY


def test_the_export_drops_a_dismissed_profile_proposal(project, scene):
    test_a_profile_review_joins_the_training_data(project, scene)
    counts = export(project.root)
    assert (counts["used: profile"], counts["preference pairs"]) == (1, 1)
    example, = exported(project)
    assert chosen(example) == {"now": NOW, "proposals": []}
    pair, = exported(project, "dpo.jsonl")
    assert "Lia si fida del viandante" in pair["rejected"]


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def attempt(task, reply, proposals, **details):
    return {
        "time": "2026-12-01T10:00:00+00:00", "task": task, "session": "s", "model": "m", "instructions_hash": "h",
        "prompt": [{"role": "system", "content": "x"}], "response": json.dumps(reply), "proposals": proposals,
        **details,
    }


def review(task, entry_id, decision, **details):
    return {"time": "2026-12-01T10:01:00+00:00", "task": task, "id": entry_id, "by": "tester", "decision": decision,
            **details}


def test_the_export_keeps_approved_names_merges_and_archivings_not_restored(project):
    link = {"person": 1, "names": ["Nessel", "il mercante"], "memories": [1], "reason": "Lo chiamano così."}
    reorganize = {
        "merges": [{"numbers": [1, 2], "text": "Lia ha venduto la mappa.", "source": "vissuto"}],
        "archives": [{"number": 3, "reason": "Superato."}, {"number": 4, "reason": "Superato."}],
    }
    write_jsonl(training_dir(project) / "proposals.jsonl", [
        attempt("aliases", {"links": [link]}, [{"names": ["nessel", "il mercante"], "ids": ["a1", "a2"],
                                                        "outcome": "accepted"}]),
        attempt("aliases", {"links": [link]}, [{"names": ["nessel"], "outcome": "accepted"}]),
        attempt("reorganize", reorganize, [
            {"kind": "merge", "outcome": "accepted", "id": "m1"},
            {"kind": "archive", "outcome": "accepted", "id": "r3"},
            {"kind": "archive", "outcome": "accepted", "id": "r4"},
        ]),
        attempt("summary", {}, []),
        attempt("unify", {"repetitions": []}, []),
    ])
    write_jsonl(training_dir(project) / "reviews.jsonl", [
        review("aliases", "a1", "approved", text="Nessel"),
        review("aliases", "a2", "dismissed", text="il mercante"),
        review("merge", "m1", "approved", text="Lia ha venduto la mappa al viandante.", source="vissuto"),
        review("archive", "r4", "approved"),
    ])
    counts = export(project.root)
    assert counts["left out: aliases: collected before entry ids"] == 1
    assert counts["left out: summary: not reviewed by the tester"] == 1
    assert counts["left out: unify: not reviewed by the tester"] == 1
    aliases, reorganized = (chosen(example) for example in exported(project))
    assert aliases == {"links": [{**link, "names": ["Nessel"]}]}
    assert reorganized == {
        "merges": [{**reorganize["merges"][0], "text": "Lia ha venduto la mappa al viandante."}],
        "archives": [reorganize["archives"][0]],
    }
    assert counts["preference pairs"] == 2


def test_the_export_takes_now_as_the_tester_left_it(project):
    now = {**NOW, "mood": "inquieta"}
    folder = training_dir(project)
    attempts = [
        attempt("profile", {"now": now, "proposals": []}, [], change=change) for change in ("kept", "undone", "fixed")
    ]
    write_jsonl(folder / "proposals.jsonl", attempts)
    write_jsonl(folder / "reviews.jsonl", [
        review("now", "undone", "dismissed"),
        review("now", "fixed", "approved", now={**now, "mood": "serena"}),
    ])

    counts = export(project.root)

    assert (counts["used: profile"], counts["left out: profile: «Now» undone"]) == (2, 1)
    assert [chosen(example)["now"]["mood"] for example in exported(project)] == ["inquieta", "serena"]


def test_undoing_now_or_correcting_it_by_hand_is_a_review(project, scene):
    settings = json.loads(project.settings_path.read_text(encoding="utf-8"))
    project.settings_path.write_text(json.dumps({**settings, "memory_data_collection": True}), encoding="utf-8")
    router = profiles_router(project, lambda: settings_for(project, True), lambda _profile: JsonProvider(
        {"now": {**NOW, "mood": "inquieta"}, "proposals": []},
    ))
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[MemoryEntry(
        id="m1", session=scene.id, message_numbers=[3], status="approved", text="Ho dato una mappa al viandante",
        source="vissuto in prima persona", evidence=[],
    )]))
    endpoint(router, "POST", "/analyze")(scene.id)
    change, = read_scene_archive(project, scene).card_history
    attempt_record, = (record for record in records(training_dir(project) / "proposals.jsonl") if record["task"] == "profile")
    assert attempt_record["change"] == change.id

    editor = WorldCards(project, scene.world, "it", scene.cards)
    card = project.card_path(scene.cards, "lia")
    fixed = card.read_text(encoding="utf-8").replace("mood: inquieta", "mood: serena")
    editor.record_manual_change("lia", card, fixed)
    archive = read_scene_archive(project, scene)
    # Undoing the player's own change is no verdict on the model; undoing the model's is.
    for latest in reversed(archive.card_history[:]):
        undo_change(project, scene.cards, "lia", archive, latest.id)

    reviews = records(training_dir(project) / "reviews.jsonl")
    assert [(item["task"], item["id"], item["decision"], item.get("now", {}).get("mood")) for item in reviews] == [
        ("now", change.id, "approved", "serena"), ("now", change.id, "dismissed", None),
    ]
