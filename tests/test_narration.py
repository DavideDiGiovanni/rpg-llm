import pytest

import app.memories as memories
from app.i18n import AppError
from app.main import PlayerTurn, Regeneration, ReplyEdit, VariantChoice, create_app
from app.provider import ChatResult, ProviderError
from app.storage import Session
from tests.conftest import drain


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
        for route in app.routes if hasattr(route, "methods") for method in route.methods
    }


def saved(events):
    return Session.model_validate(events[-1]["session"])


def test_reply_is_streamed_and_saved(project, make_scene):
    scene = make_scene([])
    routes = endpoints(project, Narrator("Lia alza la lanterna."))
    events = drain(routes[("POST", "/api/sessions/{session_id}/turn")](scene.id, PlayerTurn(content="Saluto Lia.")))
    assert "".join(event["text"] for event in events if "text" in event) == "Lia alza la lanterna."
    assert [message.content for message in saved(events).messages[-2:]] == ["Saluto Lia.", "Lia alza la lanterna."]


def test_pass_turn_lets_the_scene_go_on_and_can_be_regenerated(project, make_scene):
    scene = make_scene([])

    class OpeningNarrator:
        requests = []

        def chat(self, messages):
            self.requests.append(messages)
            return "*Lia solleva la lanterna e ti osserva.* «Chi va là?»"

    provider = OpeningNarrator()
    routes = endpoints(project, provider)
    turn = routes[("POST", "/api/sessions/{session_id}/turn")]
    result = saved(drain(turn(scene.id, PlayerTurn(pass_turn=True))))
    assert result.messages[-2].opening_pass
    assert result.messages[-2].content == "Il giocatore passa il turno."
    assert result.messages[-1].content.startswith("*Lia solleva")
    assert "# PNG principale\n# Lia" in provider.requests[0][0]["content"]
    assert "# Turno passato" in provider.requests[0][0]["content"]
    assert "non parla, non agisce" in provider.requests[0][0]["content"]
    assert scene.messages[0].content in provider.requests[0][0]["content"]
    result = saved(drain(turn(scene.id, PlayerTurn(pass_turn=True, content="Il re e la regina discutono."))))
    assert len(result.messages) == len(scene.messages) + 4
    assert result.messages[-2].direction == "Il re e la regina discutono."
    direction = "Indicazione del giocatore per questo tratto: Il re e la regina discutono."
    assert direction in provider.requests[1][0]["content"]

    regenerate = routes[("POST", "/api/sessions/{session_id}/regenerate")]
    count = len(result.messages)
    result = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count))))
    assert result.messages[-2].opening_pass
    assert "# Turno passato" in provider.requests[2][0]["content"]
    assert len(result.messages[-1].variants) == 2
    edited = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count, content="Saluto Lia."))))
    assert not edited.messages[-2].opening_pass
    assert edited.messages[-1].variants == []
    assert "# Turno passato" not in provider.requests[3][0]["content"]
    assert provider.requests[3][-1]["content"] == "Saluto Lia."


def test_regenerate_keeps_the_versions_until_the_next_turn(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Prima risposta.")])
    routes = endpoints(project, Narrator("Seconda risposta.", "Terza risposta.", "Risposta al turno."))
    regenerate = routes[("POST", "/api/sessions/{session_id}/regenerate")]
    count = len(scene.messages)
    reply = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count)))).messages[-1]
    assert (reply.content, reply.variants) == ("Seconda risposta.", ["Prima risposta.", "Seconda risposta."])
    edited = saved(drain(regenerate(scene.id, Regeneration(expected_message_count=count, content="Saluto Berto."))))
    assert edited.messages[-2].content == "Saluto Berto."
    assert edited.messages[-1].variants == ["Prima risposta.", "Seconda risposta.", "Terza risposta."]
    chosen = routes[("PUT", "/api/sessions/{session_id}/variant")](scene.id, VariantChoice(expected_message_count=count, index=0))
    assert chosen.messages[-1].content == "Prima risposta."
    turn = saved(drain(routes[("POST", "/api/sessions/{session_id}/turn")](scene.id, PlayerTurn(content="Proseguo."))))
    assert (turn.messages[-3].content, turn.messages[-3].variants) == ("Prima risposta.", [])


def test_edit_reply_changes_the_shown_version(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Lia annuisce.")])
    routes = endpoints(project, Narrator())
    edited = routes[("PUT", "/api/sessions/{session_id}/reply")](
        scene.id, ReplyEdit(expected_message_count=len(scene.messages), content="Lia annuisce lentamente."),
    )
    assert edited.messages[-1].content == "Lia annuisce lentamente."


def test_analyzed_turn_cannot_be_redone(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Lia annuisce.")])
    archive = memories.MemoryArchive(analyzed={scene.id: len(scene.messages)})
    memories.save_archive(project, scene, archive)
    routes = endpoints(project, Narrator("Altra risposta."))
    state = routes[("GET", "/api/sessions/{session_id}/last-turn")](scene.id)
    assert (state.editable, state.reason) == (False, "The memory analysis already covers the last turn.")
    with pytest.raises(AppError) as error:
        routes[("POST", "/api/sessions/{session_id}/regenerate")](
            scene.id, Regeneration(expected_message_count=len(scene.messages)),
        )
    assert error.value.status_code == 409
    drain(routes[("POST", "/api/sessions/{session_id}/turn")](scene.id, PlayerTurn(content="Proseguo.")))


def test_stopped_reply_keeps_the_written_text(project, make_scene):
    scene = make_scene([])
    routes = endpoints(project, Narrator("Lia alza la lanterna e guarda il ponte."))
    response = routes[("POST", "/api/sessions/{session_id}/turn")](scene.id, PlayerTurn(content="Saluto Lia."))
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
    events = drain(routes[("POST", "/api/sessions/{session_id}/turn")](scene.id, PlayerTurn(content="Saluto Lia.")))
    assert events[-1] == {"error": "The Ollama reply stopped before the end."}
    assert project.read(scene.id).messages == scene.messages
