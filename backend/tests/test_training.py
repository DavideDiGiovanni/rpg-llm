import json

import pytest

from app.i18n import AppError
from app.llm.memory_log import memory_log_path
from app.llm.provider import ChatResult, Settings, default_memory_profile
from app.llm.settings_api import DataCollectionChoice, settings_router
from app.memories.analysis import COLLECTION_MAX_PROPOSALS, analysis_messages, extract
from app.memories.checks import HeuristicMemory, UnverifiedMemory, validate_proposal
from app.memories.models import EntryReview, ManualMemory, MemoryEdit
from app.memories.routes import memories_router
from app.training.collection import training_dir
from app.training.export import export
from tests.conftest import FakeProvider
from tests.test_memories import LONG_SCENE, first_batch_valid, proposal, reply


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def endpoints(project, provider, collecting):
    settings = Settings.read(project.settings_path).model_copy(update={"memory_data_collection": collecting})
    router = memories_router(project, lambda: settings, lambda _profile: provider)
    routes = {route.path.rsplit("/", 1)[-1]: route.endpoint for route in router.routes}
    return routes["analyze"], routes["{entry_id}"], routes["text"], routes["manual"]


@pytest.mark.parametrize(("text", "source", "check"), [
    ("Lia ti ha dato un consiglio", "detto da Lia", "second_person"),
    ("Lia ha dato un consiglio al viandante", "sentito dal narratore", "narrator_source"),
    ("Lia ha detto segui il sentiero lungo il canale e poi gira a destra verso il mercato", "detto da Lia",
     "copied_words"),
])
def test_collecting_flags_heuristic_failures_instead_of_rejecting(dialogue, text, source, check):
    dialogue.messages[1].content = (
        "«Segui il sentiero lungo il canale e poi gira a destra verso il mercato,» *dice Lia.*"
    )
    flagged = proposal("Segui il sentiero lungo il canale").model_copy(update={"text": text, "source": source})
    with pytest.raises(HeuristicMemory) as error:
        validate_proposal(flagged, dialogue, "Lia", 0, 2)
    assert error.value.check == check
    entry = validate_proposal(flagged, dialogue, "Lia", 0, 2, collecting=True)
    assert entry.flagged_by == check


def test_collecting_still_rejects_a_quote_missing_from_the_transcript(dialogue):
    with pytest.raises(UnverifiedMemory) as error:
        validate_proposal(proposal("Il suo nome è Lia."), dialogue, "Lia", 0, 2, collecting=True)
    assert error.value.check == "quote_mismatch"


def test_collecting_flags_proposals_past_the_limit_without_a_second_attempt(dialogue):
    log, schemas = [], []
    quote = "Segui il sentiero lungo il canale"

    class Provider:
        def structured_chat(self, messages, schema):
            schemas.append(schema)
            texts = [
                "Lia ti ha indicato il canale", *(f"Lia ha consigliato il percorso numero {n}" for n in range(1, 5)),
            ]
            return ChatResult(content=reply(*((2, quote, text) for text in texts)), done_reason="stop")

    messages = analysis_messages(dialogue, "Lia", [], 0, 2, 0, instructions="Estrai", language="it", player_name="Ada")
    batch = extract(
        default_memory_profile(), lambda _profile: Provider(), dialogue, "Lia", messages, 0, 2, 0, set(), log.append,
        language="it", collecting=True,
    )
    assert schemas[0]["properties"]["proposals"]["maxItems"] == COLLECTION_MAX_PROPOSALS
    assert [entry.flagged_by for entry in batch.additions] == [
        "second_person", None, None, "proposal_limit", "proposal_limit",
    ]
    assert [record["attempt"] for record in log] == [1]
    assert [outcome["outcome"] for outcome in log[0]["proposals"]] == [
        "flagged", "accepted", "accepted", "flagged", "flagged",
    ]


def test_collection_off_writes_no_training_data(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review, _edit, _add = endpoints(project, FakeProvider(first_batch_valid), collecting=False)
    entry = analyze(scene.id).entries[0]
    review(scene.id, entry.id, EntryReview(status="dismissed", reason="trivial"))
    assert not training_dir(project).exists()
    assert all("prompt" not in record for record in records(memory_log_path(project)))


def two_valid_proposals(first_new):
    if first_new != 1:
        return reply()
    return reply((3, "«Vai alla Taverna del Falco,» dice Lia.", "Lia ha consigliato la Taverna del Falco"),
                 (3, "Lia sorride.", "Lia ha sorriso al viandante"))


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
    _analyze, _review, _edit, add = endpoints(project, FakeProvider(first_batch_valid), collecting=True)
    entry, = add(scene.id, manual()).entries
    assert (entry.status, entry.origin, entry.message_numbers) == ("approved", "manual", [3])
    for wrong, status in ((manual(message=1), 422), (manual(quote="Lia canta una ballata."), 422), (manual(), 409)):
        with pytest.raises(AppError) as error:
            add(scene.id, wrong)
        assert error.value.status_code == status
    added, = records(training_dir(project) / "reviews.jsonl")
    assert (added["decision"], added["message_number"], added["quote"]) == ("added", 3, "Vai alla Taverna del Falco")


def test_export_joins_reviews_and_memories_added_by_hand(project, make_scene):
    scene = make_scene(LONG_SCENE)
    analyze, review, edit, add = endpoints(project, FakeProvider(two_valid_proposals), collecting=True)
    first, second = analyze(scene.id).entries
    assert export(project.root)["left out: memories: pending decisions"] == 1

    review(scene.id, first.id, EntryReview(status="dismissed", reason="trivial"))
    edit(scene.id, second.id, MemoryEdit(text="Lia ha sorriso a Lasher", source="vissuto in prima persona"))
    review(scene.id, second.id, EntryReview(status="approved"))
    add(scene.id, manual())
    counts = export(project.root)
    assert (counts["used"], counts["preference pairs"]) == (2, 1)

    examples = records(training_dir(project) / "export" / "sft.jsonl")
    expected = [json.loads(example["messages"][-1]["content"])["proposals"] for example in examples]
    assert [[memory["text"] for memory in batch] for batch in expected] == [
        ["Lia ha sorriso a Lasher", "Lia ha indicato al viandante la Taverna del Falco"], [],
    ]
    assert examples[0]["messages"][0]["role"] == "system" and examples[0]["message_range"] == [1, 3]
    pair, = records(training_dir(project) / "export" / "dpo.jsonl")
    assert "Lia ha consigliato la Taverna del Falco" in pair["rejected"]
    assert export(project.root, model="altro-modello")["used"] == 0
