import json

import app.memories as memories
import app.world as world
from app.main import PlayerTurn, create_app
from app.provider import ChatResult
from app.storage import Session
from tests.conftest import drain

TURN = " Le lanterne del ponte oscillano nel vento della sera e Lia controlla il registro." * 40


class GameProvider:
    """Plays the game, the summary and both analyses, recording which task ran in which order."""

    def __init__(self):
        self.tasks = []
        self.summary_requests = []
        self.memory_prompts = []

    def chat(self, messages):
        if messages[0]["content"].startswith("Aggiorna il riepilogo"):
            self.tasks.append("summary")
            self.summary_requests.append(messages[1]["content"])
            return "Lia e il viandante sono al ponte, al tramonto."
        self.tasks.append("game")
        return "*Lia annuisce.*"

    def structured_chat(self, messages, schema):
        if "eventi" in schema["properties"]:
            self.tasks.append("world")
            return ChatResult(content=json.dumps({"eventi": [], "personaggi": [], "luoghi": []}), done_reason="stop")
        self.tasks.append("memories")
        self.memory_prompts.append(messages[0]["content"])
        return ChatResult(content=json.dumps({"proposals": []}), done_reason="stop")


def test_compaction_updates_memories_and_world_first(project, make_scene):
    settings = json.loads(project.settings_path.read_text())
    # The game preset keeps its 32k window: a low threshold triggers the compaction.
    settings["compaction_threshold"] = 0.15
    settings["language"] = "it"
    project.settings_path.write_text(json.dumps(settings))
    scene = make_scene([(f"Parlo con Lia.{TURN}", f"*Lia risponde.*{TURN}") for _ in range(4)])
    archive = memories.MemoryArchive(entries=[memories.MemoryEntry(
        id="m1", session=scene.id, message_numbers=[3], status="approved", source="vissuto in prima persona",
        text="Lia ha chiesto il pedaggio al viandante", evidence=[memories.MemoryEvidence(message_number=3, quote="Lia risponde")],
    )])
    memories.save_archive(project, scene, archive)

    provider = GameProvider()
    app = create_app(project.root, lambda _profile: provider)
    play = next(route.endpoint for route in app.routes if getattr(route, "path", "").endswith("/turn"))
    updated = Session.model_validate(drain(play(scene.id, PlayerTurn(content="Saluto Lia.")))[-1]["session"])

    phases = list(dict.fromkeys(provider.tasks))
    assert phases == ["memories", "world", "summary", "game"], provider.tasks
    assert provider.memory_prompts
    assert all(prompt == project.prompt_rules("memory", "it") for prompt in provider.memory_prompts)
    assert "Già registrato, da non ripetere" in provider.summary_requests[0]
    assert "Lia ha chiesto il pedaggio al viandante" in provider.summary_requests[0]
    assert updated.compaction is not None
    assert memories.read_memories(project, scene).analyzed_messages == len(scene.messages)
    assert world.read_world(project, scene).analyzed[scene.id] == len(scene.messages)


def test_short_scene_does_not_run_the_analyses(project, make_scene):
    scene = make_scene([("Parlo con Lia.", "*Lia risponde.*")])
    provider = GameProvider()
    app = create_app(project.root, lambda _profile: provider)
    play = next(route.endpoint for route in app.routes if getattr(route, "path", "").endswith("/turn"))
    drain(play(scene.id, PlayerTurn(content="Saluto Lia.")))
    assert provider.tasks == ["game"]
