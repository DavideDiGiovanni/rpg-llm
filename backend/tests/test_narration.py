import json

import pytest

from app.core.models import Message, SceneSelection, Session
from app.core.prompts import prompt_text
from app.i18n import AppError
from app.llm.provider import ChatResult, ProviderError, Settings
from app.main import create_app
from app.memories.archive import save_archive
from app.memories.models import MemoryArchive
from app.memories.recall import recall_messages
from app.scenes.context import compact_prefix, story_messages
from app.scenes.prompting import out_of_game_answer
from app.scenes.routes import OutOfGameTurn, Regeneration, ReplyEdit, VariantChoice
from app.scenes.transcript import narrator_message_numbers, transcript_items
from tests.conftest import all_routes, drain, player_turn, start_player_turn


class Narrator:
    """Answers each game request with the next of its replies, in pieces when it streams."""

    def __init__(self, *replies, stream=True):
        self.replies = list(replies)
        if stream:
            self.stream_chat = self.pieces

    def chat_with_usage(self, messages):
        return ChatResult(content=self.replies.pop(0))

    def pieces(self, messages):
        reply = self.replies.pop(0)
        words = reply.split(" ")
        for index, word in enumerate(words):
            yield word if index == len(words) - 1 else f"{word} "
        yield ChatResult(content=reply, prompt_tokens=100)


def endpoints(project, provider):
    app = create_app(project.root, lambda _profile: provider)
    return {
        (method, route.path): route.endpoint
        for route in all_routes(app) if hasattr(route, "methods") for method in route.methods
    }


def saved(events):
    return Session.model_validate(events[-1]["session"])


def say(project, routes, scene, content):
    """The events of the narrator's reply to the player's turn."""
    return player_turn(project, lambda path: routes[("POST", path)], scene.id, content)


def test_reply_is_streamed_and_saved(project, make_scene):
    scene = make_scene([])
    routes = endpoints(project, Narrator("Lia alza la lanterna."))
    events = say(project, routes, scene, "Saluto Lia.")
    assert "".join(event["text"] for event in events if "text" in event) == "Lia alza la lanterna."
    assert [message.content for message in saved(events).messages[-3::2]] == ["Saluto Lia.", "Lia alza la lanterna."]


def test_regenerate_keeps_the_versions_until_the_next_turn(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Prima risposta.")])
    routes = endpoints(project, Narrator("Seconda risposta.", "Terza risposta.", "Risposta al turno."))
    regenerate = routes[("POST", "/api/sessions/{session_id}/regenerate")]
    count = len(scene.messages)
    reply = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count)))).messages[-1]
    assert (reply.content, reply.variants) == ("Seconda risposta.", ["Prima risposta.", "Seconda risposta."])
    again = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count))))
    assert again.messages[-1].variants == ["Prima risposta.", "Seconda risposta.", "Terza risposta."]
    chosen = routes[("PUT", "/api/sessions/{session_id}/variant")](scene.id, VariantChoice(expected_message_count=count, index=0))
    assert chosen.messages[-1].content == "Prima risposta."
    turn = saved(say(project, routes, scene, "Proseguo."))
    assert (turn.messages[-5].content, turn.messages[-5].variants) == ("Prima risposta.", [])


def test_edit_reply_changes_the_shown_version(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Lia annuisce.")])
    routes = endpoints(project, Narrator())
    edited = routes[("PUT", "/api/sessions/{session_id}/reply")](
        scene.id, ReplyEdit(expected_message_count=len(scene.messages), content="Lia annuisce lentamente."),
    )
    assert edited.messages[-1].content == "Lia annuisce lentamente."


def test_analyzed_turn_cannot_be_redone(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Lia annuisce.")])
    archive = MemoryArchive(analyzed={scene.id: len(scene.messages)})
    save_archive(project, scene.cards, scene.character, archive)
    routes = endpoints(project, Narrator("Altra risposta."))
    state = routes[("GET", "/api/sessions/{session_id}/last-turn")](scene.id)
    assert (state.editable, state.reason) == (False, "The memory analysis already covers the last turn.")
    with pytest.raises(AppError) as error:
        routes[("POST", "/api/sessions/{session_id}/regenerate")](
            scene.id, Regeneration(expected_message_count=len(scene.messages)),
        )
    assert error.value.status_code == 409
    say(project, routes, scene, "Proseguo.")


def test_stopped_reply_keeps_the_written_text(project, make_scene):
    scene = make_scene([])
    routes = endpoints(project, Narrator("Lia alza la lanterna e guarda il ponte."))
    response = start_player_turn(project, lambda path: routes[("POST", path)], scene.id, "Saluto Lia.")
    routes[("POST", "/api/sessions/{session_id}/stop")](scene.id)
    events = drain(response)
    assert saved(events).messages[-1].content == "Lia"


def test_failed_reply_leaves_the_scene_unchanged(project, make_scene):
    scene = make_scene([])

    class Broken:
        def stream_chat(self, messages):
            yield "Lia "
            raise ProviderError("error.ollama.interrupted")

    routes = endpoints(project, Broken())
    events = say(project, routes, scene, "Saluto Lia.")
    assert events[-1] == {"error": "The Ollama reply stopped before the end."}
    # The player's turn stays recorded, and the narrator's turn can be played again.
    messages = project.read(scene.id).messages
    assert messages[:-2] == scene.messages and messages[-1].content == "Saluto Lia."


def out_of_game_scene(project, make_scene):
    """A scene with a story turn, an out-of-game exchange and another story turn."""
    scene = make_scene([("Saluto Lia.", "Lia alza la lanterna."), ("Lia mi conosce?", "Sì, di vista."),
                        ("Entro nella locanda.", "La locanda è piena.")])
    for message in scene.messages[3:5]:
        message.out_of_game = True
    project.save(scene)
    return scene


@pytest.mark.parametrize(("verbosity", "reminded"), [("brief", True), ("balanced", False), ("descriptive", True)])
def test_the_player_turn_ends_with_a_reminder_of_the_reply_length(project, make_scene, italian, verbosity, reminded):
    scene = make_scene([("Saluto Lia.", "Lia alza la lanterna.")])
    settings = json.loads(project.settings_path.read_text(encoding="utf-8"))
    project.settings_path.write_text(json.dumps({**settings, "verbosity": verbosity}), encoding="utf-8")

    class Recorder:
        def __init__(self):
            self.requests = []

        def chat(self, messages):
            self.requests.append(messages)
            return "*Lia annuisce.*"

    provider = Recorder()
    say(project, endpoints(project, provider), scene, "Leggo al tavolo.")

    expected = f"[{project.npc_name(scene, scene.played)}] Leggo al tavolo.\n\n{prompt_text('turns.narrator', 'it')}"
    if reminded:
        expected += "\n\n" + prompt_text(f"length.reminder.narrator.{verbosity}", "it")
    assert provider.requests[0][-1]["content"] == expected


def test_out_of_game_exchange_is_marked_for_the_narrator(project, make_scene, italian):
    scene = make_scene([("Saluto Lia.", "Lia alza la lanterna.")])

    class Recorder:
        def __init__(self):
            self.requests = []

        def chat(self, messages):
            self.requests.append(messages)
            return ["[Fuori gioco] Sì, Lia ti conosce di vista.", "*Lia annuisce.*"][len(self.requests) - 1]

    provider = Recorder()
    routes = endpoints(project, provider)
    ask = routes[("POST", "/api/sessions/{session_id}/out-of-game")]
    result = saved(drain(ask(scene.id, OutOfGameTurn(content="Lia mi conosce già?"))))
    question, answer = result.messages[-2:]
    assert question.out_of_game and answer.out_of_game
    assert answer.content == "Sì, Lia ti conosce di vista."
    assert "# Fuori gioco" in provider.requests[0][0]["content"]
    assert provider.requests[0][-1]["content"].startswith("[Fuori gioco] Lia mi conosce già?\n\n(Rispondi fuori gioco")

    result = saved(say(project, routes, scene, "Saluto Lia con un cenno."))
    assert not result.messages[-1].out_of_game
    assert "# Fuori gioco" not in provider.requests[1][0]["content"]
    assert [message["content"] for message in provider.requests[1][-3:-1]] == [
        "[Fuori gioco] Lia mi conosce già?", "[Fuori gioco] Sì, Lia ti conosce di vista.",
    ]


def test_analyses_leave_out_the_out_of_game_exchange(project, make_scene):
    scene = out_of_game_scene(project, make_scene)
    end = len(scene.messages)
    assert narrator_message_numbers(scene, 0, end) == [1, 3, 7]
    request = recall_messages(scene, "Lia", [], 0, end, 0, instructions="", language="it")
    assert "Lia mi conosce?" not in request[1]["content"] and "Sì, di vista." not in request[1]["content"]
    assert [entry["message_number"] for entry in transcript_items(scene, 0, end)] == [1, 2, 3, 6, 7]
    assert narrator_message_numbers(scene, 3, 5) == []


def test_summary_leaves_out_the_out_of_game_exchange(project, make_scene):
    scene = out_of_game_scene(project, make_scene)
    requests = []

    class Summarizer:
        def chat_with_usage(self, messages):
            requests.append(messages)
            return ChatResult(content="Il viandante entra nella locanda.", done_reason="stop")

    settings = Settings.read(project.settings_path)
    compact_prefix(
        scene.messages, 0, len(scene.messages), "", settings, 200, lambda _profile: Summarizer(),
        project.scene_authors(scene),
    )
    sent = "".join(message["content"] for request in requests for message in request)
    assert "Entro nella locanda." in sent
    assert "Lia mi conosce?" not in sent and "Sì, di vista." not in sent


def test_regenerate_with_direction_keeps_it_with_its_version(project, make_scene, italian):
    scene = make_scene([("Chiedo a Lia del furto.", "Lia racconta del furto.")])
    requests = []

    class Recorder:
        def chat(self, messages):
            requests.append(messages)
            return ["Lia scuote la testa.", "Lia sorride.", "Lia annuisce."][len(requests) - 1]

    routes = endpoints(project, Recorder())
    regenerate = routes[("POST", "/api/sessions/{session_id}/regenerate")]
    count = len(scene.messages)
    direction = "Lia non sa del furto."
    reply = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count, direction=direction)))).messages[-1]
    assert f"# Regia per questa versione\nScrivi la risposta seguendo questa indicazione di regia: {direction}\n" in (
        requests[0][-1]["content"]
    )
    assert "# Regia" not in requests[0][0]["content"]
    reply = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count)))).messages[-1]
    assert reply.variants == ["Lia racconta del furto.", "Lia scuote la testa.", "Lia sorride."]
    assert reply.variant_directions == ["", direction, ""]
    assert "# Regia" not in requests[1][-1]["content"]
    routes[("PUT", "/api/sessions/{session_id}/variant")](scene.id, VariantChoice(expected_message_count=count, index=1))

    result = saved(say(project, routes, scene, "Saluto."))
    kept = next(message for message in result.messages if message.content == "Lia scuote la testa.")
    assert (kept.variants, kept.variant_directions, kept.direction) == ([], [], direction)


@pytest.mark.parametrize(("language", "tag"), [("en", "[Out of game]"), ("it", "[Fuori gioco]")])
def test_out_of_game_marker_follows_the_language(language, tag):
    history = [Message(role="user", content="?", out_of_game=True)]

    assert story_messages(history, language, {}) == [{"role": "user", "content": f"{tag} ?"}]
    assert out_of_game_answer(f"{tag} Yes.") == "Yes."


def test_out_of_game_answer_drops_the_narration_after_it():
    answer = "No, non lo sa.\n\n*I passi si avvicinano.*\n\n*Due guardie compaiono.*"
    assert out_of_game_answer(answer) == "No, non lo sa."
    assert out_of_game_answer("[Fuori gioco] Sì.\n\nNon far avanzare la scena.") == "Sì."
    assert out_of_game_answer("*Il sole cala.*\n\nÈ sera.") == "*Il sole cala.*\n\nÈ sera."


def test_the_narrators_opening_can_be_regenerated_with_a_direction(project, campaign):
    openings = iter(["*Il ponte all'alba.*", "*Il ponte di notte.*"])
    requests = []

    class Narrator:
        def chat(self, messages):
            requests.append(messages)
            return next(openings)

    app = create_app(project.root, lambda _profile: Narrator())
    endpoints = {(next(iter(route.methods)), route.path): route.endpoint for route in all_routes(app) if hasattr(route, "methods")}
    scene = endpoints["POST", "/api/sessions"](SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))

    updated = endpoints["POST", "/api/sessions/{session_id}/opening/regenerate"](
        scene.id, Regeneration(expected_message_count=1, direction="È notte fonda."),
    )

    opening = updated.messages[0]
    assert (opening.content, opening.variants) == ("*Il ponte di notte.*", ["*Il ponte all'alba.*", "*Il ponte di notte.*"])
    assert opening.variant_directions == ["", "È notte fonda."]
    assert requests[0][-1]["content"] in requests[1][-1]["content"] and "È notte fonda." in requests[1][-1]["content"]
