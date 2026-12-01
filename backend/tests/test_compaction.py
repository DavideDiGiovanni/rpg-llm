import json

import pytest

import app.world.state as world
from app.core.models import Session
from app.llm.provider import ChatResult, default_memory_profile
from app.main import create_app
from app.memories.archive import read_memories, save_archive
from app.memories.models import MemoryArchive, MemoryEntry, MemoryEvidence
from app.memories.prompts import memory_instructions
from app.scenes.context import ContextError, summarize
from app.scenes.routes import PlayerTurn
from tests.conftest import all_routes, drain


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
    archive = MemoryArchive(entries=[MemoryEntry(
        id="m1", session=scene.id, message_numbers=[3], status="approved", source="vissuto in prima persona",
        text="Lia ha chiesto il pedaggio al viandante", evidence=[MemoryEvidence(message_number=3, quote="Lia risponde")],
    )])
    save_archive(project, scene, archive)

    provider = GameProvider()
    app = create_app(project.root, lambda _profile: provider)
    play = next(route.endpoint for route in all_routes(app) if getattr(route, "path", "").endswith("/turn"))
    updated = Session.model_validate(drain(play(scene.id, PlayerTurn(content="Saluto Lia.")))[-1]["session"])

    phases = list(dict.fromkeys(provider.tasks))
    assert phases == ["memories", "world", "summary", "game"], provider.tasks
    assert provider.memory_prompts
    assert all(prompt == memory_instructions(project, "it") for prompt in provider.memory_prompts)
    assert "Già registrato, da non ripetere" in provider.summary_requests[0]
    assert "Lia ha chiesto il pedaggio al viandante" in provider.summary_requests[0]
    assert updated.compaction is not None
    assert read_memories(project, scene).analyzed_messages == len(scene.messages)
    assert world.read_world(project, scene).analyzed[scene.id] == len(scene.messages)


def test_short_scene_does_not_run_the_analyses(project, make_scene):
    scene = make_scene([("Parlo con Lia.", "*Lia risponde.*")])
    provider = GameProvider()
    app = create_app(project.root, lambda _profile: provider)
    play = next(route.endpoint for route in all_routes(app) if getattr(route, "path", "").endswith("/turn"))
    drain(play(scene.id, PlayerTurn(content="Saluto Lia.")))
    assert provider.tasks == ["game"]


def test_summary_retry_preserves_prompt_and_stops_when_context_is_full():
    profile = default_memory_profile()
    options = profile.options.model_copy(update={"num_ctx": 1024, "num_predict": 128})
    profile = profile.model_copy(update={"options": options})
    requests = []

    class Provider:
        def __init__(self, options):
            self.options = options

        def chat_with_usage(self, messages):
            requests.append((self.options.num_predict, self.options.num_ctx, messages))
            return ChatResult(content="", prompt_tokens=850, done_reason="length")

    with pytest.raises(ContextError) as error:
        summarize("", ["Lia chiude il ponte."], profile, 128, lambda attempt: Provider(attempt.options), language="it")

    assert error.value.key == "error.compaction.truncated"
    assert [(limit, context) for limit, context, _ in requests] == [(128, 1024), (174, 1024)]
    assert requests[0][2] == requests[1][2]
