import json

from app.llm.provider import ChatResult, Settings
from app.memories.archive import memory_markdown
from app.memories.models import MemoryEntry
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


def test_the_export_leaves_out_first_person_analyses(project):
    path = training_dir(project) / "proposals.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "time": "2026-11-30T10:00:00+00:00", "session": "s", "character": "lia", "model": "m", "voice": "first",
        "instructions_hash": "h", "messages": [1, 5], "attempt": 1, "response": '{"ricordi":[]}', "proposals": [],
        "prompt": [{"role": "system", "content": "x"}],
    }
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    counts = export(project.root)
    assert counts["left out: first-person analysis"] == 1 and counts["used"] == 0
