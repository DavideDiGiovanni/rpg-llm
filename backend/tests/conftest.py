import asyncio
import json
from pathlib import Path
from shutil import copy, copytree

import pytest

from app.core.models import CampaignRequest, Message, SceneSelection, Session
from app.core.storage import Project
from app.llm import provider
from app.llm.provider import ChatResult
from app.paths import REPO_ROOT
from app.scenes.routes import TurnMessage, TurnMove, TurnPlay


REPOSITORY = REPO_ROOT
# The example world of the tests, kept apart from the worlds being played.
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def all_routes(app):
    """The routes of the app, including those of its routers: FastAPI keeps an included router as one route."""
    def walk(routes):
        for route in routes:
            router = getattr(route, "original_router", None)
            if router is None:
                yield route
            else:
                yield from walk(router.routes)
    return list(walk(app.routes))


def drain(response):
    """The JSON events of a streamed reply."""
    async def collect():
        return [json.loads(line) async for line in response.body_iterator]
    return asyncio.run(collect())


def start_player_turn(project, route, scene_id, content):
    """The character played takes the turn, writes content and calls the narrator: the streamed reply of the narrator.

    route gives the endpoint of a POST path.
    """
    scene = project.read(scene_id)
    expected = len(scene.messages)
    if scene.current_seat() != scene.played:
        route("/api/sessions/{session_id}/turns/move")(scene_id, TurnMove(expected_message_count=expected, action="take"))
    route("/api/sessions/{session_id}/turns/write")(
        scene_id, TurnMessage(expected_message_count=expected, seat=scene.played, content=content),
    )
    play = route("/api/sessions/{session_id}/turns/play")
    return play(scene_id, TurnPlay(expected_message_count=expected + 2, narrator=True))


def player_turn(project, route, scene_id, content):
    """The events of the narrator's reply to the player's content (see start_player_turn)."""
    return drain(start_player_turn(project, route, scene_id, content))


NO_REPETITIONS = {"repetitions": []}


class JsonProvider:
    """Answers every structured chat with the same JSON reply and keeps the sources and schema of each request."""

    def __init__(self, reply):
        self.reply = reply
        self.requests = []
        self.system_prompts = []
        self.schemas = []

    def structured_chat(self, messages, schema):
        self.system_prompts.append(messages[0]["content"])
        self.requests.append(json.loads(messages[1]["content"]))
        self.schemas.append(schema)
        return ChatResult(content=json.dumps(self.reply), done_reason="stop")


class FakeProvider:
    """Answers structured chats with replies chosen by the first new message number of each batch.

    The unification at the end of an analysis gets the unify reply, by default no repetitions.
    """

    def __init__(self, reply, unify=NO_REPETITIONS):
        self.reply = reply
        self.unify = unify
        self.batches = []
        self.unify_requests = []

    def structured_chat(self, messages, schema):
        sources = json.loads(messages[1]["content"])
        if "first_new" in sources:
            self.unify_requests.append(sources)
            return ChatResult(content=json.dumps(self.unify), done_reason="stop")
        first_new = sources["new_messages"][0]["message_number"]
        self.batches.append(first_new)
        return ChatResult(content=self.reply(first_new), done_reason="stop")


@pytest.fixture(autouse=True)
def no_used_models():
    """No test leaves a model to unload, so the shutdown of a later app never calls a real Ollama."""
    yield
    provider.USED_MODELS.clear()


@pytest.fixture
def project(tmp_path):
    copytree(FIXTURES / "worlds", tmp_path / "worlds")
    (tmp_path / "config").mkdir()
    copy(REPOSITORY / "config" / "settings.example.json", tmp_path / "config" / "settings.json")
    return Project(tmp_path)


@pytest.fixture
def italian(project):
    """Italian settings, for the tests that check the Italian prompts."""
    settings = json.loads(project.settings_path.read_text(encoding="utf-8"))
    project.settings_path.write_text(json.dumps({**settings, "language": "it"}), encoding="utf-8")


@pytest.fixture
def campaign(project):
    return project.create_campaign(CampaignRequest(name="Prova", world="mondo-senza-nome"))


@pytest.fixture
def make_scene(project, campaign):
    def make(turns):
        # Each test scene starts with the previous ones closed and on a free story date.
        for summary in project.summaries():
            if summary.campaign == campaign.id and not summary.closed:
                project.close_scene(project.read(summary.id))
        current = project.campaign(campaign.id)
        if any(scene.campaign == current.id and scene.date == current.date for scene in project.summaries()):
            current.date = current.date.advance(1, current.date.moment)
            project.save_campaign(current)
        scene = project.create(
            SceneSelection(campaign=campaign.id, location="valdombra", character="lia", played="viandante"),
        )
        for player, narrator in turns:
            scene.messages += [
                Message(role="user", content=player, author="viandante"), Message(role="assistant", content=narrator),
            ]
        project.save(scene)
        return scene
    return make


@pytest.fixture
def dialogue():
    return Session(
        id="check", campaign="c", world="mondo-senza-nome", location="valdombra", character="lia",
        played="viandante", updated_at="2026-01-01T00:00:00Z",
        messages=[
            Message(role="user", content="Chiedo un consiglio.", author="viandante"),
            Message(role="assistant", content=(
                "*Lia ti guarda.*\n\n«Segui il sentiero lungo il canale,» *dice Lia.*\n\n"
                "«Io prenderò il traghetto,» *aggiunge Berto.*"
            )),
        ],
    )
