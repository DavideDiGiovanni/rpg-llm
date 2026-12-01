import json

from app.llm.provider import ChatResult, Settings
from app.memories.archive import memory_markdown
from app.memories.models import MemoryEntry, memory_id
from app.memories.routes import memories_router
from app.training.collection import training_dir
from app.training.export import export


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
        reply = {"ricordi": self.memories} if "ricordi" in schema["properties"] else {"ripetizioni": []}
        return ChatResult(content=json.dumps(reply), done_reason="stop")


def recalled(text, number, intensity="strong"):
    return {"ricordo": text, "messaggio": number, "intensita": intensity}


def analyze(project, provider):
    settings = Settings.read(project.settings_path).model_copy(update={"memory_voice": "first", "language": "it"})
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
    assert system["content"].startswith("Sei il personaggio indicato in tu_sei")
    sources = json.loads(user["content"])
    assert sources["tu_sei"] == "Lia"
    assert {message["ruolo"] for message in sources["scena"]} == {"narratore", "giocatore (Viandante)"}
    assert [message["message_number"] for message in sources["scena"]] == list(range(1, len(scene.messages) + 1))
    numbers = provider.schemas[0]["$defs"]["RecalledMemory"]["properties"]["messaggio"]["enum"]
    assert numbers == list(range(1, len(scene.messages) + 1))


def test_first_person_memories_tell_the_narrator_who_is_speaking():
    entry = MemoryEntry(
        id="m1", text="Lasher mi ha lasciato un biglietto.", source="vissuto in prima persona", intensity="strong",
        evidence=[], session="s", message_numbers=[3], status="approved", voice="first",
    )
    assert "«io» è Marta" in memory_markdown("Marta", [], [entry])
    assert "«io»" not in memory_markdown("Marta", [], [entry.model_copy(update={"voice": "third"})])


def test_the_export_rebuilds_first_person_recollections(project):
    kept = {"ricordo": "Lasher mi ha lasciato un biglietto.", "messaggio": 3, "intensita": "strong"}
    dropped = {"ricordo": "Ho guardato fuori dalla finestra.", "messaggio": 5, "intensita": "light"}
    record = {
        "time": "2026-11-30T10:00:00+00:00", "session": "s", "character": "lia", "model": "m", "voice": "first",
        "instructions_hash": "h", "messages": [1, 5], "attempt": 1,
        "response": json.dumps({"ricordi": [kept, dropped]}), "prompt": [{"role": "system", "content": "x"}],
        "proposals": [{"id": memory_id(memory["ricordo"]), "outcome": "accepted"} for memory in (kept, dropped)],
    }
    edited = "Lasher mi ha lasciato un biglietto al banco."
    reviews = [
        {"id": memory_id(kept["ricordo"]), "decision": "approved", "text": edited},
        {"id": memory_id(dropped["ricordo"]), "decision": "dismissed"},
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
        "ricordi": [{**kept, "ricordo": edited}],
    }
