import json

import pytest

from app.llm.provider import ChatResult, Settings
from app.memories.archive import memory_markdown, save_archive
from app.memories.models import MemoryArchive, MemoryEntry, Recollection, memory_id
from app.memories.recall import RECALL_SCHEMA
from app.memories.routes import memories_router
from app.training.collection import training_dir
from app.training.export import export


pytestmark = pytest.mark.usefixtures("italian")
TURNS = [
    ("Chiedo un consiglio a Lia.", "Lia ti indica il sentiero lungo il canale."),
    ("La ringrazio.", "Lia sorride e torna al banco."),
]


class RecallProvider:
    """Answers the recollection with the given memories and the unification with no repetitions."""

    def __init__(self, memories):
        self.memories = memories
        self.requests = []
        self.schemas = []

    def structured_chat(self, messages, schema):
        self.requests.append(messages)
        self.schemas.append(schema)
        reply = {"memories": self.memories} if "memories" in schema["properties"] else {"repetitions": []}
        return ChatResult(content=json.dumps(reply), done_reason="stop")


def recalled(text, number, intensity="strong"):
    return {"memory": text, "message": number, "intensity": intensity}


def analyze(project, provider):
    settings = Settings.read(project.settings_path).model_copy(update={"language": "it"})
    router = memories_router(project, lambda: settings, lambda _profile: provider)
    return next(route.endpoint for route in router.routes if route.path == router.prefix + "/analyze")


def test_the_npc_recalls_its_presence_in_the_first_person(project, make_scene):
    scene = make_scene(TURNS)
    provider = RecallProvider([
        recalled("Il viandante mi ha chiesto un consiglio e gli ho indicato il canale.", 3),
        recalled("Ti ho sorriso e sono tornata al banco.", 5, "light"),
        recalled("Ho visto un drago sopra il canale.", 99),
    ])
    result = analyze(project, provider)(scene.id)
    assert result.rejected_proposals == 1
    entries = {entry.text: entry for entry in result.entries}
    advice = entries["Il viandante mi ha chiesto un consiglio e gli ho indicato il canale."]
    assert (advice.voice, advice.status, advice.source) == ("first", "pending", "vissuto in prima persona")
    assert advice.message_numbers == [3] and advice.evidence[0].quote == "Lia ti indica il sentiero lungo il canale."
    assert advice.flagged_by is None
    # The heuristic checks keep the memory and mark it for the review.
    assert entries["Ti ho sorriso e sono tornata al banco."].flagged_by == "second_person"
    system, user = provider.requests[0]
    assert system["content"].startswith("Sei il personaggio indicato in you_are")
    sources = json.loads(user["content"])
    assert sources["you_are"] == "Lia"
    assert {message["role"] for message in sources["scene"]} == {"narrator", "Viandante"}
    assert [message["message_number"] for message in sources["scene"]] == list(range(1, len(scene.messages) + 1))
    numbers = provider.schemas[0]["$defs"]["RecalledMemory"]["properties"]["message"]["enum"]
    assert numbers == list(range(1, len(scene.messages) + 1))


def test_first_person_memories_tell_the_narrator_who_is_speaking():
    entry = MemoryEntry(
        id="m1", text="Lasher mi ha lasciato un biglietto.", source="vissuto in prima persona", intensity="strong",
        evidence=[], session="s", message_numbers=[3], status="approved", voice="first",
    )
    assert "«io» è Marta" in memory_markdown("Marta", [], [entry], "it")
    assert "«io»" not in memory_markdown("Marta", [], [entry.model_copy(update={"voice": "third"})], "it")


def test_the_export_rebuilds_first_person_recollections(project):
    kept = {"memory": "Lasher mi ha lasciato un biglietto.", "message": 3, "intensity": "strong"}
    dropped = {"memory": "Ho guardato fuori dalla finestra.", "message": 5, "intensity": "light"}
    record = {
        "time": "2026-11-30T10:00:00+00:00", "session": "s", "character": "lia", "model": "m", "voice": "first",
        "instructions_hash": "h", "messages": [1, 5], "attempt": 1,
        "response": json.dumps({"memories": [kept, dropped]}), "prompt": [{"role": "system", "content": "x"}],
        "proposals": [{"id": memory_id(memory["memory"]), "outcome": "accepted"} for memory in (kept, dropped)],
    }
    edited = "Lasher mi ha lasciato un biglietto al banco."
    reviews = [
        {"id": memory_id(kept["memory"]), "decision": "approved", "text": edited},
        {"id": memory_id(dropped["memory"]), "decision": "dismissed"},
    ]
    directory = training_dir(project)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "proposals.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    (directory / "reviews.jsonl").write_text("".join(json.dumps(event) + "\n" for event in reviews), encoding="utf-8")
    counts = export(project.root)
    assert (counts["used: recall"], counts["preference pairs"]) == (1, 1)
    example = json.loads((directory / "export" / "sft.jsonl").read_text(encoding="utf-8"))
    assert example["task"] == "recall"
    assert json.loads(example["messages"][-1]["content"]) == {
        "memories": [{**kept, "memory": edited}],
    }


def test_a_recollection_keeps_the_six_most_intense_memories_without_telling_the_model():
    intensities = ["light", "strong", "light", "indelible", "light", "strong", "light", "strong"]
    recollection = Recollection.model_validate({"memories": [
        {"memory": f"Ricordo numero {number}.", "message": number, "intensity": intensity}
        for number, intensity in enumerate(intensities, start=1)
    ]})

    assert [memory.message for memory in recollection.memories] == [1, 2, 3, 4, 6, 8]
    assert "maxItems" not in json.dumps(RECALL_SCHEMA)


def test_copies_of_memories_already_held_are_dropped_and_the_third_person_is_flagged(project, make_scene):
    scene = make_scene(TURNS)
    held = MemoryEntry(
        id="held", text="Alla locanda ho visto della polvere bianca impigliata in uno spago sotto la porta di cucina.",
        source="vissuto in prima persona", intensity="strong", evidence=[], session="earlier", message_numbers=[2],
        status="approved", voice="first",
    )
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[held]))
    advice = "Il viandante mi ha chiesto un consiglio e gli ho indicato il sentiero lungo il canale."
    provider = RecallProvider([
        recalled("Alla locanda avevo visto della polvere bianca impigliata in uno spago sotto la porta di cucina.", 1),
        recalled(advice, 3),
        recalled("Il viandante mi aveva chiesto un consiglio e gli avevo indicato il sentiero lungo il canale.", 3),
        recalled("Lia è tornata al banco sorridendo.", 5, "light"),
    ])

    result = analyze(project, provider)(scene.id)

    proposed = {entry.text: entry.flagged_by for entry in result.entries if entry.session == scene.id}
    assert proposed == {advice: None, "Lia è tornata al banco sorridendo.": "third_person"}
    assert result.rejected_proposals == 2


def test_each_memory_is_read_on_its_own_and_long_or_unanchored_ones_reach_the_review_flagged(project, make_scene):
    scene = make_scene(TURNS)
    advice = "Il viandante mi ha chiesto un consiglio e gli ho indicato il sentiero lungo il canale."
    long_memory = advice + " " + " ".join(["Ci ho ripensato a lungo, mentre tornavo al banco."] * 12)
    provider = RecallProvider([
        {"memory": "Un ricordo senza numero di messaggio.", "message": "tre", "intensity": "light"},
        recalled(long_memory, 3),
        recalled("Ho sognato un drago d'argento sopra le montagne lontane.", 5, "light"),
    ])

    result = analyze(project, provider)(scene.id)

    proposed = {entry.text: entry.flagged_by for entry in result.entries if entry.session == scene.id}
    shortened = next(text for text in proposed if text.startswith(advice))
    assert len(shortened) <= 500 and shortened.endswith(".") and proposed[shortened] == "shortened"
    assert proposed["Ho sognato un drago d'argento sopra le montagne lontane."] == "unanchored"
    assert result.rejected_proposals == 1
    assert "maxLength" not in json.dumps(provider.schemas[0]["$defs"]["RecalledMemory"]["properties"]["memory"])
