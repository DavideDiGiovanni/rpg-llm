import json

import pytest

from app.i18n import AppError
from app.llm.memory_log import memory_log_path
from app.llm.provider import Settings
from app.llm.settings_api import DataCollectionChoice, settings_router
from app.memories.models import EntryReview, ManualMemory, MemoryEdit
from app.memories.routes import memories_router
from app.training.collection import training_dir
from app.training.export import export
from tests.conftest import FakeProvider
from tests.test_memories import ADVICE, LONG_SCENE, advice, reply


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def endpoints(project, provider, collecting):
    settings = Settings.read(project.settings_path).model_copy(update={"memory_data_collection": collecting})
    router = memories_router(project, lambda: settings, lambda _profile: provider)
    routes = {route.path.rsplit("/", 1)[-1]: route.endpoint for route in router.routes}
    return routes["analyze"], routes["{entry_id}"], routes["text"], routes["manual"]


def test_collection_off_writes_no_training_data(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review, _edit, _add = endpoints(project, FakeProvider(advice), collecting=False)
    entry = analyze(scene.id).entries[0]
    review(scene.id, entry.id, EntryReview(status="dismissed", reason="trivial"))
    assert not training_dir(project).exists()
    assert all("prompt" not in record for record in records(memory_log_path(project)))


def two_valid_proposals(first_new):
    if first_new != 1:
        return reply()
    return reply((3, ADVICE), (3, "Ho sorriso al viandante"))


def test_collection_on_writes_attempts_and_reviews(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review, edit, _add = endpoints(project, FakeProvider(two_valid_proposals), collecting=True)
    first, second = analyze(scene.id).entries
    review(scene.id, first.id, EntryReview(status="dismissed", reason="trivial"))
    edit(scene.id, second.id, MemoryEdit(text="Lia ha detto il suo nome", source="detto da Lia"))
    review(scene.id, second.id, EntryReview(status="approved", reason="wording"))

    attempts = records(training_dir(project) / "proposals.jsonl")
    assert attempts
    assert all(record["prompt"] and record["schema"] and record["instructions_hash"] for record in attempts)
    assert {outcome["id"] for record in attempts for outcome in record["proposals"]} >= {first.id, second.id}
    assert all("prompt" not in record for record in records(memory_log_path(project)))

    reviews = records(training_dir(project) / "reviews.jsonl")
    assert [(event["id"], event["decision"], event["reason"], event["by"]) for event in reviews] == [
        (first.id, "dismissed", "trivial", "tester"),
        (second.id, "edited", None, "tester"),
        (second.id, "approved", None, "tester"),
    ]
    assert reviews[1]["model_text"] == second.text and reviews[1]["text"] == "Lia ha detto il suo nome"


def test_data_collection_option_is_saved(project):
    routes = {route.path: route.endpoint for route in settings_router(project).routes}
    snapshot = routes["/api/settings/data-collection"](DataCollectionChoice(enabled=True))
    assert snapshot.settings.memory_data_collection
    assert Settings.read(project.settings_path).memory_data_collection


def manual(message=2, quote="Vai alla Taverna del Falco", text="Lia ha indicato al viandante la Taverna del Falco"):
    return ManualMemory(message=message, quote=quote, text=text, source="detto da Lia", intensity="strong")


def test_memory_added_by_hand_is_approved_and_recorded(project, make_scene):
    scene = make_scene(LONG_SCENE)
    _analyze, _review, _edit, add = endpoints(project, FakeProvider(advice), collecting=True)
    entry, = add(scene.id, manual()).entries
    assert (entry.status, entry.origin, entry.message_numbers) == ("approved", "manual", [3])
    for wrong, status in ((manual(message=1), 422), (manual(quote="Lia canta una ballata."), 422), (manual(), 409)):
        with pytest.raises(AppError) as error:
            add(scene.id, wrong)
        assert error.value.status_code == status
    added, = records(training_dir(project) / "reviews.jsonl")
    assert (added["decision"], added["message_number"], added["quote"]) == ("added", 3, "Vai alla Taverna del Falco")


def two_proposals_with_a_short_line(first_new):
    if first_new != 1:
        return reply()
    memories = json.loads(reply((3, ADVICE), (3, "Ho sorriso al viandante")))["memories"]
    return json.dumps({"memories": [{**memory, "gist": "Ho sorriso a uno straniero"} for memory in memories]})


def test_export_joins_reviews_and_memories_added_by_hand(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review, edit, add = endpoints(project, FakeProvider(two_proposals_with_a_short_line), collecting=True)
    first, second = analyze(scene.id).entries
    assert export(project.root)["left out: recall: pending decisions"] == 1

    review(scene.id, first.id, EntryReview(status="dismissed", reason="trivial"))
    edit(scene.id, second.id, MemoryEdit(text="Ho sorriso a Lasher", source="vissuto in prima persona"))
    review(scene.id, second.id, EntryReview(status="approved"))
    add(scene.id, manual())
    counts = export(project.root)
    assert (counts["used: recall"], counts["preference pairs"]) == (1, 1)

    example, = records(training_dir(project) / "export" / "sft.jsonl")
    expected = json.loads(example["messages"][-1]["content"])["memories"]
    assert [memory["memory"] for memory in expected] == [
        "Ho sorriso a Lasher", "Lia ha indicato al viandante la Taverna del Falco",
    ]
    # The fields of the model's format stay, the short line included.
    assert [(list(memory), memory["gist"]) for memory in expected] == [
        (["memory", "message", "intensity", "gist"], "Ho sorriso a uno straniero"),
        (["intensity", "message", "memory", "gist"], ""),
    ]
    assert example["messages"][0]["role"] == "system" and example["message_range"] == [1, 5]
    pair, = records(training_dir(project) / "export" / "dpo.jsonl")
    assert ADVICE in pair["rejected"]
    assert export(project.root, model="altro-modello")["used"] == 0
