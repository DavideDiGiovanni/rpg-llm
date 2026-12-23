import json
from datetime import UTC, datetime

import pytest

from app.core.cards import Card, parse_card, render_card, without_front_matter
from app.core.models import NARRATOR_SEAT, Message, SceneSelection, Session, TimeAdvance
from app.core.prompts import prompt_rules, prompt_text
from app.core.storage import NPC_NOTES, without_title
from app.core.story_time import StoryDate
from app.i18n import AppError
from app.llm.provider import ChatResult, Settings
from app.main import create_app
from app.memories.archive import memory_markdown, save_archive, time_ago
from app.memories.models import MemoryArchive, MemoryEntry, ProfileVersion
from app.memories.scene_analysis import analyze_scene_memories
from app.scenes.context import game_messages
from app.scenes.routes import (
    MessageDeletion,
    OutOfGameTurn,
    Regeneration,
    ReplyEdit,
    SceneCharacters,
    SceneDirectionChange,
    SceneExit,
    TurnMessage,
    TurnMove,
    TurnPlay,
)
from app.scenes.transcript import transcript_items
from app.scenes.turns import character_system, split_marker, who_is_here, who_you_are
from tests.conftest import all_routes, drain


pytestmark = pytest.mark.usefixtures("italian")
# The character the player plays in the scenes of these tests.
PLAYED = "viandante"
class Players:
    """Answers each streamed turn with the next reply and keeps every request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def chat_with_usage(self, messages):
        self.requests.append(messages)
        return ChatResult(content=self.replies.pop(0), done_reason="stop")

    def structured_chat(self, _messages, schema):
        return ChatResult(content=json.dumps({key: [] for key in schema["properties"]}), done_reason="stop")


def routes(project, provider=None):
    app = create_app(project.root, lambda _profile: provider)
    return {route.path: route.endpoint for route in all_routes(app) if hasattr(route, "endpoint")}


@pytest.fixture
def berto(project, campaign):
    return project.create_cast_card(campaign.cards, "# Berto\n\nIl locandiere, custode di un segreto.").id


@pytest.fixture
def turns_scene(project, campaign, berto):
    return project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", characters=["lia", berto], played=PLAYED,
    ))


def test_the_opening_is_the_narrators_first_turn(turns_scene, berto):
    assert turns_scene.messages[0].role == "assistant"
    assert turns_scene.turn_order == [NARRATOR_SEAT, "lia", berto, PLAYED]
    assert turns_scene.current_seat() == "lia"


def test_rounds_follow_the_order_of_entrance(turns_scene, berto):
    scene = turns_scene
    seats = []
    for _seat in range(5):
        scene.next_turn()
        seats.append(scene.current_seat())
    assert seats == [berto, PLAYED, NARRATOR_SEAT, "lia", berto]
    scene.call_narrator()
    assert scene.current_seat() == NARRATOR_SEAT


def test_taking_the_turn_moves_the_others_down_for_good(turns_scene, berto):
    scene = turns_scene
    scene.take_turn()
    assert scene.turn_order == [NARRATOR_SEAT, PLAYED, "lia", berto]
    assert scene.current_seat() == PLAYED
    seats = []
    for _seat in range(4):
        scene.next_turn()
        seats.append(scene.current_seat())
    assert seats == ["lia", berto, NARRATOR_SEAT, PLAYED]


def test_a_newcomer_takes_the_current_place(turns_scene, berto):
    scene = turns_scene
    scene.next_turn()
    scene.add_character("marta", len(scene.messages) - 1)
    assert scene.turn_order == [NARRATOR_SEAT, "lia", "marta", berto, PLAYED]
    assert scene.current_seat() == "marta"
    scene.remove_character("marta", len(scene.messages))
    assert scene.current_seat() == berto
    scene.remove_character("lia", len(scene.messages))
    assert scene.turn_order == [NARRATOR_SEAT, berto, PLAYED] and scene.current_seat() == berto


def test_an_entrance_in_the_narrators_turn_plays_right_after_it(turns_scene, berto):
    scene = turns_scene
    scene.call_narrator()
    scene.add_character("marta", len(scene.messages), after_current=True)
    scene.next_turn(after=NARRATOR_SEAT)
    assert scene.current_seat() == "marta"


@pytest.mark.parametrize(("reply", "expected"), [
    ("[PASSA] *Beve un sorso.*", ("*Beve un sorso.*", "pass")),
    ("  [pass]*Tace.*", ("*Tace.*", "pass")),
    ("[ESCO] «Torno in bottega.»", ("«Torno in bottega.»", "leave")),
    ("[leave] I head for the door.", ("I head for the door.", "leave")),
    ("«Buonasera.» [PASSA]", ("«Buonasera.» [PASSA]", None)),
    ("[Elowen] Mi fermo e lo guardo.", ("Mi fermo e lo guardo.", None)),
    ("[Elowen] [PASSA] *Tace.*", ("*Tace.*", "pass")),
])
def test_the_turn_marker_and_a_copied_label_are_removed(reply, expected):
    assert split_marker(reply) == expected


def test_a_character_who_leaves_on_their_own_turn_leaves_the_scene(project, turns_scene, berto):
    players = Players("[ESCO] «Torno in caserma.» Mi avvio verso la porta.")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]
    count = len(turns_scene.messages)
    seats = [seat for seat in turns_scene.turn_order if seat != "lia"]

    updated = Session.model_validate(drain(play(turns_scene.id, TurnPlay(expected_message_count=count)))[-1]["session"])

    reply = updated.messages[-1]
    assert (reply.author, reply.passed, reply.content) == ("lia", False, "«Torno in caserma.» Mi avvio verso la porta.")
    assert updated.character_exits == {"lia": len(updated.messages)}
    assert updated.turn_order == seats and updated.current_seat() == berto
    assert "[ESCO]" in players.requests[0][0]["content"]


def test_a_campaign_can_forbid_characters_to_leave_on_their_own(project, turns_scene, berto):
    campaign = project.campaign(turns_scene.campaign)
    campaign.characters_may_leave = False
    project.save_campaign(campaign)
    players = Players("[ESCO] «Torno in caserma.» Mi avvio verso la porta.")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]
    count = len(turns_scene.messages)

    updated = Session.model_validate(drain(play(turns_scene.id, TurnPlay(expected_message_count=count)))[-1]["session"])

    assert "[ESCO]" not in players.requests[0][0]["content"]
    assert updated.messages[-1].content == "«Torno in caserma.» Mi avvio verso la porta."
    assert updated.character_exits == {} and "lia" in updated.turn_order


def test_an_npc_turn_sees_only_its_own_card_and_can_pass(project, turns_scene, berto):
    players = Players("[PASSA] *Lia resta in silenzio.*")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]
    count = len(turns_scene.messages)

    updated = Session.model_validate(drain(play(turns_scene.id, TurnPlay(expected_message_count=count)))[-1]["session"])

    request, reply = updated.messages[-2:]
    assert request.turn_request and request.opening_pass and request.role == "user"
    assert (reply.author, reply.passed, reply.content) == ("lia", True, "*Lia resta in silenzio.*")
    assert updated.current_seat() == berto
    assert not reply.in_story and not reply.narrated
    messages = players.requests[0]
    system, last = messages[0]["content"], messages[-1]["content"]
    assert "Il locandiere, custode di un segreto." not in system + last
    assert "# Il tuo turno: sei Lia" in last
    assert last.startswith("# Il tuo turno: sei Lia")
    assert without_title(project.card_body(turns_scene.cards, "lia")) in last



def test_how_the_character_is_now_comes_last_beside_the_request(project, turns_scene, berto):
    path = project.card_path(turns_scene.cards, "lia")
    card = parse_card(path.read_text(encoding="utf-8"), "card.md")
    data = card.data.model_copy(update={"pending": ["Berto mi ha chiesto del ponte"], "mood": "inquieta"})
    path.write_text(render_card(Card(data=data, body=card.body)), encoding="utf-8")
    players = Players("[PASSA] *Lia resta in silenzio.*")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]

    drain(play(turns_scene.id, TurnPlay(expected_message_count=len(turns_scene.messages))))

    last = players.requests[0][-1]["content"]
    now = last.index("# Adesso")
    assert now > last.index("Lia") and last.count("Berto mi ha chiesto del ponte") == 1
    assert last.index("Berto mi ha chiesto del ponte") < last.index("Umore: inquieta")
    assert last.index("Umore: inquieta") < last.index(prompt_text("turns.answer", "it")) < last.index("Scrivi adesso")


def test_who_you_are_is_one_block_from_the_campaign_card(project, turns_scene, berto):
    path = project.card_path(turns_scene.cards, "lia")
    path.write_text("""---
reputation:
  - place: everywhere
    text: Una guardia severa.
weakness: non sa tenere un segreto
speech: secco e breve
ambition: diventare capitano
tensions:
  - ho mentito a Berto e mi pesa
relations:
  - character: berto
    bond: collega
    feeling: si fida di lui
  - name: Milo
    bond: fratello
---

# Lia

Una guardia di Valdombra.

## Aspetto

Capelli corti e cicatrice sul mento.

## Carattere

Scrupolosa.
""", encoding="utf-8")
    block = who_you_are(project, turns_scene, "lia", "it")
    assert block.startswith("## Chi sei\n\nUna guardia di Valdombra.\n\n### Carattere\nScrupolosa.")
    assert "cicatrice" not in block and "Una guardia severa." not in block
    assert prompt_text("turns.weakness", "it", text="non sa tenere un segreto") in block
    assert "## Cosa ti muove\nAmbizione: diventare capitano\nTensioni:\n- ho mentito a Berto e mi pesa" in block
    assert block.endswith(prompt_text("turns.people", "it", people="Milo (fratello)"))

def test_npc_prompts_share_the_transcript_and_end_with_the_character(project, turns_scene, berto):
    players = Players("«Ben arrivato,» *dice Lia.*", "*Berto asciuga un boccale.*")
    endpoints = routes(project, players)
    play = endpoints["/api/sessions/{session_id}/turns/play"]
    scene = Session.model_validate(drain(play(turns_scene.id, TurnPlay(expected_message_count=1)))[-1]["session"])
    drain(play(scene.id, TurnPlay(expected_message_count=len(scene.messages))))

    lia_prompt, berto_prompt = players.requests
    assert berto_prompt[0] == lia_prompt[0]
    assert berto_prompt[-1]["content"].startswith("[Lia] «Ben arrivato,» *dice Lia.*\n\n# Il tuo turno: sei Berto")


def test_a_character_turn_asks_for_a_brief_reply_in_its_last_line(project, turns_scene, berto):
    settings = json.loads(project.settings_path.read_text(encoding="utf-8"))
    project.settings_path.write_text(json.dumps({**settings, "verbosity": "brief"}), encoding="utf-8")
    players = Players("«Ben arrivato.»")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]

    drain(play(turns_scene.id, TurnPlay(expected_message_count=1)))

    write = prompt_text("turns.write", "it", name="Lia")
    reminder = prompt_text("length.reminder.character.brief", "it")
    assert players.requests[0][-1]["content"].endswith(f"{write} {reminder}")


@pytest.mark.parametrize("verbosity", ["brief", "balanced", "descriptive"])
def test_the_reply_length_follows_the_verbosity_option(project, turns_scene, verbosity):
    settings = Settings.read(project.settings_path).model_copy(update={"language": "it", "verbosity": verbosity})

    npc = character_system(project, turns_scene, settings)
    narrator = project.prompt(turns_scene, "it", verbosity=verbosity)

    assert prompt_text(f"length.character.{verbosity}", "it") in npc
    assert prompt_text(f"length.narrator_turns.{verbosity}", "it") in narrator
    assert "{length}" not in npc + narrator


def test_the_player_writes_on_their_turn_and_the_narrator_answers(project, turns_scene, berto):
    players = Players("*Il fuoco crepita.*")
    endpoints = routes(project, players)
    move = endpoints["/api/sessions/{session_id}/turns/move"]
    player = endpoints["/api/sessions/{session_id}/turns/write"]
    play = endpoints["/api/sessions/{session_id}/turns/play"]
    with pytest.raises(AppError) as early:
        player(turns_scene.id, TurnMessage(expected_message_count=1, seat=PLAYED, content="Saluto."))
    assert early.value.key == "error.turns.seat_changed"

    scene = move(turns_scene.id, TurnMove(expected_message_count=1, action="take"))
    assert scene.turn_order == [NARRATOR_SEAT, PLAYED, "lia", berto]
    scene = player(scene.id, TurnMessage(expected_message_count=1, seat=PLAYED, content="Saluto la sala."))
    request, turn = scene.messages[-2:]
    assert request.turn_request and request.content == "Turno di Viandante."
    assert (turn.role, turn.author, turn.written, turn.narrated) == ("assistant", PLAYED, True, True)
    assert scene.current_seat() == "lia"
    scene = move(scene.id, TurnMove(expected_message_count=3, action="skip"))
    scene = move(scene.id, TurnMove(expected_message_count=3, action="skip"))
    assert scene.current_seat() == NARRATOR_SEAT

    updated = Session.model_validate(drain(play(scene.id, TurnPlay(expected_message_count=3)))[-1]["session"])
    assert [message.role for message in updated.messages] == ["assistant", "user", "assistant", "user", "assistant"]
    assert updated.messages[-1].author is None
    assert updated.current_seat() == PLAYED
    narrator = players.requests[0]
    assert "# Scena a turni" in narrator[0]["content"]
    assert narrator[-1] == {
        "role": "user", "content": f"[Viandante] Saluto la sala.\n\n{prompt_text('turns.narrator', 'it')}"
                                   f"\n\n{prompt_text('length.reminder.narrator.balanced', 'it')}",
    }


def test_the_player_writes_again_without_waiting_for_the_others(project, turns_scene):
    endpoints = routes(project)
    move = endpoints["/api/sessions/{session_id}/turns/move"]
    player = endpoints["/api/sessions/{session_id}/turns/write"]
    scene = move(turns_scene.id, TurnMove(expected_message_count=1, action="take"))
    scene = player(scene.id, TurnMessage(expected_message_count=1, seat=PLAYED, content="Saluto."))
    # Lia, Berto and the narrator, then the player again.
    for _seat in range(3):
        scene = move(scene.id, TurnMove(expected_message_count=3, action="skip"))
    assert scene.current_seat() == PLAYED

    scene = player(scene.id, TurnMessage(expected_message_count=3, seat=PLAYED, content="Ancora."))

    assert [message.content for message in scene.messages[-3:]] == ["Saluto.", "Turno di Viandante.", "Ancora."]


def test_a_regenerated_turn_can_leave_the_scene(project, turns_scene):
    players = Players("«Salve.»", "[ESCO] Mi avvio verso la porta.")
    endpoints = routes(project, players)
    play = endpoints["/api/sessions/{session_id}/turns/play"]
    scene = Session.model_validate(drain(play(turns_scene.id, TurnPlay(expected_message_count=1)))[-1]["session"])
    regenerate = endpoints["/api/sessions/{session_id}/regenerate"]

    updated = Session.model_validate(drain(regenerate(scene.id, Regeneration(expected_message_count=3)))[-1]["session"])

    assert updated.messages[-1].content == "Mi avvio verso la porta."
    assert updated.character_exits == {"lia": 3} and "lia" not in updated.turn_order


def test_regenerating_an_npc_turn_keeps_its_author_and_passes(project, turns_scene):
    players = Players("«Salve.»", "[PASSA] *Tace.*")
    endpoints = routes(project, players)
    play = endpoints["/api/sessions/{session_id}/turns/play"]
    scene = Session.model_validate(drain(play(turns_scene.id, TurnPlay(expected_message_count=1)))[-1]["session"])
    regenerate = endpoints["/api/sessions/{session_id}/regenerate"]

    updated = Session.model_validate(drain(regenerate(scene.id, Regeneration(expected_message_count=3)))[-1]["session"])

    reply = updated.messages[-1]
    assert (reply.author, reply.passed, reply.variants, reply.variant_passes) == (
        "lia", True, ["«Salve.»", "*Tace.*"], [False, True],
    )
    assert "# Il tuo turno: sei Lia" in players.requests[-1][-1]["content"]
    assert updated.turn_index == scene.turn_index


def test_analyses_name_the_author_of_each_turn(project, turns_scene):
    turns_scene.messages += [
        Message(role="user", content="Turno di Lia.", opening_pass=True, turn_request=True),
        Message(role="assistant", content="«Salve.»", author="lia"),
        Message(role="user", content="Turno di Lia.", opening_pass=True, turn_request=True),
        Message(role="assistant", content="*Tace.*", author="lia", passed=True),
    ]
    items = transcript_items(turns_scene, 0, len(turns_scene.messages), authors={"lia": "Lia (tu)"})
    assert [item["role"] for item in items] == ["narrator", "Lia (tu)"]


def test_deleting_an_npc_turn_gives_the_turn_back_to_it(project, turns_scene, berto):
    players = Players("«Salve.»")
    endpoints = routes(project, players)
    scene = Session.model_validate(drain(endpoints["/api/sessions/{session_id}/turns/play"](
        turns_scene.id, TurnPlay(expected_message_count=1),
    ))[-1]["session"])
    delete = endpoints["/api/sessions/{session_id}/last-message/delete"]

    updated = delete(scene.id, MessageDeletion(expected_message_count=3))

    assert updated.messages == turns_scene.messages
    assert updated.current_seat() == "lia"
    with pytest.raises(AppError) as opening:
        delete(scene.id, MessageDeletion(expected_message_count=1))
    assert opening.value.status_code == 409


def test_deleting_the_players_turn_gives_it_back(project, turns_scene):
    endpoints = routes(project)
    move = endpoints["/api/sessions/{session_id}/turns/move"]
    scene = move(turns_scene.id, TurnMove(expected_message_count=1, action="take"))
    scene = endpoints["/api/sessions/{session_id}/turns/write"](
        scene.id, TurnMessage(expected_message_count=1, seat=PLAYED, content="Saluto."),
    )
    scene = move(scene.id, TurnMove(expected_message_count=3, action="skip"))

    updated = endpoints["/api/sessions/{session_id}/last-message/delete"](scene.id, MessageDeletion(expected_message_count=3))

    assert len(updated.messages) == 1 and updated.current_seat() == PLAYED


@pytest.mark.usefixtures("cards")
def test_deleting_the_entrance_of_the_character_played_keeps_their_seat(project, campaign, berto):
    scene = project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", characters=["lia", berto], played=PLAYED, played_present=False,
    ))
    endpoints = routes(project)
    scene = endpoints["/api/sessions/{session_id}/turns/move"](scene.id, TurnMove(expected_message_count=1, action="take"))
    scene = endpoints["/api/sessions/{session_id}/turns/write"](
        scene.id, TurnMessage(expected_message_count=1, seat=PLAYED, content="Entro dalla porta."),
    )
    assert scene.messages[-1].author == PLAYED and scene.character_starts[PLAYED] == 2

    updated = endpoints["/api/sessions/{session_id}/last-message/delete"](scene.id, MessageDeletion(expected_message_count=3))

    assert PLAYED not in updated.characters and updated.current_seat() == PLAYED


def test_the_player_interprets_the_turn_of_an_npc_and_of_the_narrator(project, turns_scene, berto):
    players = Players("«Buonasera.»")
    endpoints = routes(project, players)
    write_turn = endpoints["/api/sessions/{session_id}/turns/write"]
    assert turns_scene.current_seat() == "lia"
    with pytest.raises(AppError) as other:
        write_turn(turns_scene.id, TurnMessage(expected_message_count=1, seat=berto, content="Salve."))
    assert other.value.key == "error.turns.seat_changed"

    scene = write_turn(turns_scene.id, TurnMessage(expected_message_count=1, seat="lia", content="«Chi va là?»"))
    request, turn = scene.messages[-2:]
    assert request.turn_request and request.content == "Turno di Lia."
    assert (turn.role, turn.author, turn.written) == ("assistant", "lia", True)
    assert scene.current_seat() == berto
    with pytest.raises(AppError) as regenerate:
        endpoints["/api/sessions/{session_id}/regenerate"](scene.id, Regeneration(expected_message_count=3))
    assert regenerate.value.key == "error.turns.written"

    updated = Session.model_validate(drain(endpoints["/api/sessions/{session_id}/turns/play"](
        scene.id, TurnPlay(expected_message_count=3),
    ))[-1]["session"])
    assert players.requests[0][-1]["content"].startswith("[Lia] «Chi va là?»\n\n")
    assert updated.current_seat() == PLAYED
    routes(project)["/api/sessions/{session_id}/turns/move"](scene.id, TurnMove(expected_message_count=5, action="skip"))

    scene = write_turn(updated.id, TurnMessage(expected_message_count=5, seat=NARRATOR_SEAT, content="*Piove.*"))
    request, turn = scene.messages[-2:]
    assert request.content == prompt_text("turns.narrator", "it")
    assert (turn.role, turn.author, turn.written) == ("assistant", None, True)


def test_an_npc_tells_its_own_exit_after_the_players_message(project, turns_scene, berto):
    players = Players("Mi alzo e prendo il mantello. «Devo tornare al mulino prima di sera.»")
    endpoints = routes(project, players)
    move = endpoints["/api/sessions/{session_id}/turns/move"]
    scene = move(turns_scene.id, TurnMove(expected_message_count=1, action="take"))
    scene = endpoints["/api/sessions/{session_id}/turns/write"](
        scene.id, TurnMessage(expected_message_count=1, seat=PLAYED, content="Saluto Lia."),
    )
    exit_scene = endpoints["/api/sessions/{session_id}/characters/{character}/exit"]

    updated = Session.model_validate(drain(exit_scene(
        scene.id, "lia", SceneExit(expected_message_count=3, own_turn=True),
    ))[-1]["session"])

    assert [message.role for message in updated.messages] == ["assistant", "user", "assistant", "user", "assistant"]
    assert updated.messages[-1].author == "lia" and not updated.messages[-1].passed
    assert updated.character_exits == {"lia": 5}
    assert updated.current_seat() == berto and "lia" not in updated.turn_order
    assert "In questo turno lasci la scena" in players.requests[0][-1]["content"]


def test_deleting_a_turn_in_which_a_character_left_brings_them_back(project, turns_scene, berto):
    endpoints = routes(project, Players("[ESCO] «Torno in caserma.»"))
    scene = Session.model_validate(drain(endpoints["/api/sessions/{session_id}/turns/play"](
        turns_scene.id, TurnPlay(expected_message_count=1),
    ))[-1]["session"])
    assert endpoints["/api/sessions/{session_id}/last-turn"](scene.id).deletable

    updated = endpoints["/api/sessions/{session_id}/last-message/delete"](scene.id, MessageDeletion(expected_message_count=3))

    assert updated.messages == turns_scene.messages and updated.character_exits == {}
    assert updated.turn_order == turns_scene.turn_order and updated.current_seat() == "lia"


def test_deleting_a_narrated_exit_brings_the_character_back_without_moving_the_turn(project, turns_scene, berto):
    endpoints = routes(project, Players("*Berto se ne va.*"))
    drain(endpoints["/api/sessions/{session_id}/characters/{character}/exit"](
        turns_scene.id, berto, SceneExit(expected_message_count=1),
    ))

    updated = endpoints["/api/sessions/{session_id}/last-message/delete"](
        turns_scene.id, MessageDeletion(expected_message_count=3),
    )

    assert updated.messages == turns_scene.messages and updated.character_exits == {}
    assert sorted(updated.turn_order) == sorted(turns_scene.turn_order) and updated.current_seat() == "lia"


def test_the_narrator_only_shows_an_entrance_and_the_newcomer_speaks_first(project, campaign, berto):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia"]))
    players = Players("*La porta si apre: entra Berto, il grembiule macchiato di farina.*")
    add = routes(project, players)["/api/sessions/{session_id}/characters"]

    updated = Session.model_validate(drain(add(
        scene.id, SceneCharacters(characters=[berto], expected_message_count=1),
    ))[-1]["session"])

    system = players.requests[0][0]["content"]
    assert "Mostra soltanto l'ingresso" in system and "o una battuta" not in system
    assert "Non far parlare né agire Lia, Berto" in system
    assert updated.current_seat() == berto


def test_deleting_a_first_entrance_takes_the_newcomer_back_out(project, campaign, berto):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia"]))
    endpoints = routes(project, Players("*Entra Berto, scrollandosi la pioggia dal mantello.*"))
    drain(endpoints["/api/sessions/{session_id}/characters"](
        scene.id, SceneCharacters(characters=[berto], expected_message_count=1),
    ))
    assert endpoints["/api/sessions/{session_id}/last-turn"](scene.id).deletable

    updated = endpoints["/api/sessions/{session_id}/last-message/delete"](scene.id, MessageDeletion(expected_message_count=3))

    assert updated.messages == scene.messages
    assert updated.characters == ["lia"] and berto not in updated.character_starts
    assert updated.turn_order == scene.turn_order and updated.current_seat() == "lia"


def test_an_npc_receives_nothing_from_before_its_entrance_nor_out_of_game(project, campaign, berto):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia"]))
    scene.messages += [
        Message(role="user", content="Confido un segreto a Lia."),
        Message(role="assistant", content="*Lia annuisce.*"),
        Message(role="user", content="Domanda al master.", out_of_game=True),
        Message(role="assistant", content="Risposta del master.", out_of_game=True),
    ]
    players = Players("*Entra Berto.*", "«Buonasera.»", "«Dimmi.»")
    endpoints = routes(project, players)
    project.save(scene)
    drain(endpoints["/api/sessions/{session_id}/characters"](
        scene.id, SceneCharacters(characters=[berto], expected_message_count=len(scene.messages)),
    ))
    play = endpoints["/api/sessions/{session_id}/turns/play"]
    newcomer = Session.model_validate(drain(play(scene.id, TurnPlay(expected_message_count=7)))[-1]["session"])
    assert newcomer.messages[-1].author == berto

    seen = "\n".join(message["content"] for message in players.requests[1])
    assert "*Entra Berto.*" in seen
    for hidden in ("Confido un segreto", "*Lia annuisce.*", "al master", "del master", scene.messages[0].content):
        assert hidden not in seen


@pytest.mark.parametrize(("present_from", "summarized"), [(0, True), (1, True), (2, False), (4, False)])
def test_an_npc_gets_the_summary_only_if_it_was_there_for_part_of_it(present_from, summarized):
    history = [Message(role=role, content=f"Messaggio {index}.") for index, role in
               enumerate(("assistant", "user", "assistant", "user"))]

    messages = game_messages(
        "Regole", history, None, 2, "Riassunto.", {PLAYED: "Viandante"}, language="it", present_from=present_from,
    )

    assert ("Riassunto." in messages[0]["content"]) == summarized


def test_an_npc_hears_only_the_reputation_of_where_it_lives(project, turns_scene, berto):
    card = project.card_path(turns_scene.cards, PLAYED)
    card.write_text(
        "---\nreputation:\n- place: everywhere\n  text: Paga sempre i debiti.\n"
        "- place: valdombra\n  text: Ha rotto il ponte.\n---\n" + without_front_matter(card.read_text(encoding="utf-8")),
        encoding="utf-8",
    )
    players = Players("«Salve.»")

    drain(routes(project, players)["/api/sessions/{session_id}/turns/play"](turns_scene.id, TurnPlay(expected_message_count=1)))

    seen = "\n".join(message["content"] for message in players.requests[0])
    assert "Paga sempre i debiti." in seen and "Ha rotto il ponte." not in seen


LIA_CARD = """---
home: valdombra
reputation:
  - place: valdombra
    text: Una guardia onesta.
  - place: valdombra/locanda
    text: Beve al bancone.
strengths: Tira di spada come nessuno.
weakness: ""
speech: Frasi brevi.
ambition: Diventare capitano della guardia.
goals:
  - Scoprire chi annacqua il vino
relations:
  - character: berto
    bond: amica
    feeling: Lo crede un ladro.
---

# Lia

Lia, guardia di Valdombra.

## Aspetto

Porta una spada antica.

## Carattere

Teme di deludere il padre.
"""


@pytest.fixture
def cards(project, campaign, berto):
    project.card_path(campaign.cards, "lia").write_text(LIA_CARD, encoding="utf-8")
    project.card_path(campaign.cards, berto).write_text(
        "---\nhome: valdombra\nreputation:\n  - place: valdombra\n    text: Annacqua il vino.\n---\n\n"
        "# Berto\n\nIl locandiere, custode di un segreto.\n",
        encoding="utf-8",
    )


def narrator_system(project, scene):
    """The narrator's system prompt once the player has spoken and the NPCs skipped their turns."""
    players = Players("*Il fuoco crepita.*")
    endpoints = routes(project, players)
    move = endpoints["/api/sessions/{session_id}/turns/move"]
    scene = move(scene.id, TurnMove(expected_message_count=1, action="take"))
    scene = endpoints["/api/sessions/{session_id}/turns/write"](
        scene.id, TurnMessage(expected_message_count=1, seat=PLAYED, content="Saluto la sala."),
    )
    move(scene.id, TurnMove(expected_message_count=3, action="skip"))
    move(scene.id, TurnMove(expected_message_count=3, action="skip"))
    drain(endpoints["/api/sessions/{session_id}/turns/play"](scene.id, TurnPlay(expected_message_count=3)))
    return players.requests[0][0]["content"]


@pytest.mark.usefixtures("cards")
def test_the_narrator_of_a_scene_in_turns_gets_only_a_portrait_of_each_npc(project, turns_scene):
    (project.npc_campaign_dir(turns_scene, "lia") / NPC_NOTES).parent.mkdir(parents=True, exist_ok=True)
    (project.npc_campaign_dir(turns_scene, "lia") / NPC_NOTES).write_text("Nasconde una lettera.", encoding="utf-8")

    system = narrator_system(project, turns_scene)

    for seen in (
        "Lia, guardia di Valdombra.", "Porta una spada antica.", "Punti di forza: Tira di spada come nessuno.",
        "Una guardia onesta.", "Il locandiere, custode di un segreto.", "Annacqua il vino.",
    ):
        assert seen in system
    for hidden in (
        "Teme di deludere il padre.", "Frasi brevi.", "Lo crede un ladro.", "Beve al bancone.", "Punti di debolezza",
        "Nasconde una lettera.", "# Cosa sanno", "Diventare capitano", "Vita interiore",
    ):
        assert hidden not in system


@pytest.mark.usefixtures("cards")
def test_the_narrator_is_told_which_npcs_are_absent(project, campaign, berto):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))

    prompt = project.prompt(scene, "it")

    assert "# Personaggi con una scheda assenti\nBerto, Viandante.\n" in prompt


def play_two_turns(project, scene, *replies):
    """Lia's turn, then Berto's: the last part of each prompt."""
    players = Players(*replies)
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]
    scene = Session.model_validate(drain(play(scene.id, TurnPlay(expected_message_count=1)))[-1]["session"])
    drain(play(scene.id, TurnPlay(expected_message_count=len(scene.messages))))
    return [request[-1]["content"] for request in players.requests]


@pytest.mark.usefixtures("cards")
def test_an_npc_turn_knows_who_is_here(project, turns_scene):
    lia, berto = play_two_turns(project, turns_scene, "«Salve.»", "*Berto annuisce.*")

    assert "# Chi è qui" in lia
    assert "## Berto\nIl tuo rapporto: Berto, amica: Lo crede un ladro." in lia
    # The card's relation says more than the rumor.
    assert "Annacqua il vino." not in lia
    assert "## Lia\nCosa si dice in giro: «Una guardia onesta.»" in berto
    assert "Beve al bancone." not in berto
    player = "Viandante"
    assert f"## {player}\nNon ne sai nulla oltre a ciò che vedi o scopri in gioco." in berto


@pytest.mark.usefixtures("cards")
@pytest.mark.parametrize(("bond", "shown"), [(None, "amica"), ("fidanzata", "fidanzata")])
def test_shared_memories_and_campaign_relationships_go_with_the_person(project, turns_scene, bond, shown):
    now = datetime.now(UTC)
    save_archive(project, turns_scene.cards, "lia", MemoryArchive(
        entries=[
            MemoryEntry(
                id=f"m{index}", session=turns_scene.id, message_numbers=[1], status="approved",
                source="vissuto in prima persona", text=text, evidence=[],
            )
            for index, text in enumerate(["Berto mi ha offerto da bere", "Ho pattugliato le mura"])
        ],
        profile=[ProfileVersion(
            id="r-berto", person="Berto", text="Ora si fida di lui.", bond=bond, origin="manual", status="approved",
            created_at=now,
        )],
    ))

    lia, _berto = play_two_turns(project, turns_scene, "«Salve.»", "*Berto annuisce.*")

    berto_block = lia.split("## Berto\n", 1)[1]
    # The campaign rewrites the relationship; without a bond of its own the card's still holds.
    assert berto_block.startswith(
        f"Il tuo rapporto: Ora si fida di lui.\nLegame: {shown}\n"
        "Ciò che ricordi che riguarda questa persona:\n"
    )
    assert "- Berto mi ha offerto da bere." in berto_block
    # Each memory appears once: the rest stays in the general memories.
    assert lia.count("Berto mi ha offerto da bere") == 1 and lia.count("Ora si fida di lui.") == 1
    # The campaign relationship replaces the card's in the block; the card stays whole above it.
    assert "Lo crede un ladro." not in berto_block.split("\n\n", 1)[0]
    assert "Ho pattugliato le mura." in lia


@pytest.mark.usefixtures("cards")
def test_the_player_character_can_enter_the_scene_later(project, campaign, berto):
    scene = project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", characters=["lia", berto], played=PLAYED, played_present=False,
    ))
    assert PLAYED not in scene.characters and PLAYED not in scene.turn_order
    player = "Viandante"
    narrator = project.prompt(scene, "it")
    assert f"# Personaggi con una scheda assenti\n{player}" in narrator
    assert f"# {player}" not in narrator

    players = Players("«Salve, Berto.»")
    endpoints = routes(project, players)
    move = endpoints["/api/sessions/{session_id}/turns/move"]
    drain(endpoints["/api/sessions/{session_id}/turns/play"](scene.id, TurnPlay(expected_message_count=1)))
    lia = players.requests[0][-1]["content"]
    assert f"## {player}" not in lia and f"- {player}:" not in players.requests[0][0]["content"]

    # Passing before the first message gives up the entrance.
    scene = move(scene.id, TurnMove(expected_message_count=3, action="take"))
    assert scene.current_seat() == PLAYED
    scene = move(scene.id, TurnMove(expected_message_count=3, action="skip"))
    assert PLAYED not in scene.turn_order and scene.current_seat() == berto

    move(scene.id, TurnMove(expected_message_count=3, action="take"))
    scene = endpoints["/api/sessions/{session_id}/turns/write"](
        scene.id, TurnMessage(expected_message_count=3, seat=PLAYED, content="Entro dalla porta."),
    )
    assert scene.character_starts[PLAYED] == 4 and PLAYED in scene.present_characters()
    assert "- " + player + ": è presente dal messaggio 5" in project.prompt(scene, "it")


@pytest.mark.usefixtures("cards")
def test_a_turn_can_be_skipped_while_the_player_character_is_out_of_the_scene(project, campaign, berto):
    scene = project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", characters=["lia", berto], played=PLAYED, played_present=False,
    ))
    seats = scene.turn_order
    move = routes(project)["/api/sessions/{session_id}/turns/move"]
    skipped = move(scene.id, TurnMove(expected_message_count=1, action="skip"))
    assert skipped.turn_order == seats and skipped.turn_index == (scene.turn_index + 1) % len(seats)


def test_a_scene_with_the_narrator_alone_starts_on_the_narrator(project, campaign):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", played=PLAYED, played_present=False))
    assert scene.current_seat() == NARRATOR_SEAT

    stored = json.loads(project.scene_path(scene).read_text(encoding="utf-8"))
    stored["turn_index"] = 1
    assert Session.model_validate(stored).current_seat() == NARRATOR_SEAT


@pytest.mark.usefixtures("cards")
def test_the_narrator_treats_every_character_alike(project, turns_scene):
    prompt = project.prompt(turns_scene, "it")
    player = "Viandante"

    assert "Narrate everyone in the third person" in prompt
    assert f"# Personaggio in scena\n# {player}" in prompt
    assert "# Personaggio del giocatore" not in prompt and "PNG" not in prompt


@pytest.mark.usefixtures("cards")
@pytest.mark.parametrize(("narrator", "direction"), [(True, "Arriva una pattuglia."), (False, "Lia chiede del carro.")])
def test_a_turn_can_start_with_a_direction(project, turns_scene, narrator, direction):
    players = Players("*Arriva una pattuglia.*")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]
    assert turns_scene.current_seat() == "lia"

    updated = Session.model_validate(drain(play(turns_scene.id, TurnPlay(
        expected_message_count=1, narrator=narrator, direction=direction,
    )))[-1]["session"])

    assert f"Scrivi la risposta seguendo questa indicazione di regia: {direction}" in players.requests[0][-1]["content"]
    assert (updated.messages[-1].author, updated.messages[-1].variant_directions) == (
        None if narrator else "lia", [direction],
    )


@pytest.fixture
def narrator_scene(project, campaign, berto):
    return project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", characters=["lia", berto], played=NARRATOR_SEAT,
    ))


def write(project, scene, content, provider=None):
    return routes(project, provider)["/api/sessions/{session_id}/turns/write"](
        scene.id, TurnMessage(expected_message_count=len(scene.messages), seat=scene.current_seat(), content=content),
    )


def test_the_narrator_played_writes_the_opening_then_turns_as_generated_ones(project, narrator_scene, berto):
    scene = write(project, narrator_scene, "*La locanda è piena di fumo.*")
    opening = scene.messages[0]
    assert (opening.role, opening.author, opening.written) == ("assistant", None, True)
    assert scene.character_starts == {"lia": 0, berto: 0} and scene.current_seat() == "lia"

    players = Players("«Chi va là?»")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]
    scene = Session.model_validate(drain(play(scene.id, TurnPlay(expected_message_count=1)))[-1]["session"])
    move = routes(project)["/api/sessions/{session_id}/turns/move"]
    scene = move(scene.id, TurnMove(expected_message_count=3, action="take"))
    assert scene.current_seat() == NARRATOR_SEAT and scene.turn_order == [NARRATOR_SEAT, "lia", berto]

    scene = write(project, scene, "*Un tuono scuote le finestre.*")
    request, reply = scene.messages[-2:]
    assert request.turn_request and request.opening_pass and request.role == "user"
    assert (reply.role, reply.author, reply.written, reply.narrated) == ("assistant", None, True, True)
    assert scene.current_seat() == "lia"
    lia = Players("*Lia sobbalza.*")
    play = routes(project, lia)["/api/sessions/{session_id}/turns/play"]
    drain(play(scene.id, TurnPlay(expected_message_count=5)))
    messages = lia.requests[0]
    assert "*La locanda è piena di fumo.*" in messages[0]["content"]
    assert {"role": "assistant", "content": "*Un tuono scuote le finestre.*"} in messages


def test_the_narrator_played_cannot_pass_before_the_opening(project, narrator_scene):
    move = routes(project)["/api/sessions/{session_id}/turns/move"]
    with pytest.raises(AppError) as error:
        move(narrator_scene.id, TurnMove(expected_message_count=0, action="skip"))
    assert error.value.key == "error.turns.opening_needed"


@pytest.mark.usefixtures("cards")
def test_each_turn_is_logged_with_the_size_of_its_prompt(project, turns_scene):
    play = routes(project, Players("«Chi va là?»"))["/api/sessions/{session_id}/turns/play"]
    drain(play(turns_scene.id, TurnPlay(expected_message_count=1)))

    record = json.loads((project.root / ".local" / "logs" / "turns.jsonl").read_text(encoding="utf-8"))
    assert (record["session"], record["seat"]) == (turns_scene.id, "lia")
    assert set(record["estimated"]) == {"rules", "memories", "turn", "transcript"} and record["seconds"] >= 0
    prompt = (project.root / record["prompt"]).read_text(encoding="utf-8")
    assert prompt.startswith("# lia · ") and "## 1. system" in prompt
    assert "Il tuo turno: sei Lia" in prompt and prompt.rstrip().endswith("«Chi va là?»\n~~~~~")


def test_the_narrator_played_keeps_its_seat_when_passing(project, narrator_scene, berto):
    scene = write(project, narrator_scene, "*Fumo.*")
    move = routes(project)["/api/sessions/{session_id}/turns/move"]
    scene = move(scene.id, TurnMove(expected_message_count=1, action="take"))

    scene = move(scene.id, TurnMove(expected_message_count=1, action="skip"))
    assert scene.turn_order == [NARRATOR_SEAT, "lia", berto] and scene.current_seat() == "lia"
    scene = move(scene.id, TurnMove(expected_message_count=1, action="take"))
    assert scene.current_seat() == NARRATOR_SEAT


def release(project, scene, players=None):
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]
    return play(scene.id, TurnPlay(expected_message_count=len(scene.messages), release=True))


def test_the_narrator_played_hands_a_single_turn_to_its_model(project, narrator_scene, berto):
    with pytest.raises(AppError) as error:
        release(project, narrator_scene)
    assert error.value.key == "error.turns.opening_needed"
    scene = write(project, narrator_scene, "*Fumo.*")
    with pytest.raises(AppError) as other_turn:
        release(project, scene)
    assert other_turn.value.key == "error.turns.seat_changed"
    move = routes(project)["/api/sessions/{session_id}/turns/move"]
    move(scene.id, TurnMove(expected_message_count=1, action="skip"))
    move(scene.id, TurnMove(expected_message_count=1, action="skip"))

    narrated = Session.model_validate(drain(release(project, scene, Players("*Un tuono.*")))[-1]["session"])

    assert narrated.messages[-1].content == "*Un tuono.*" and not narrated.messages[-1].written
    assert narrated.played == NARRATOR_SEAT
    assert narrated.current_seat() == "lia"


def test_a_scene_saved_without_the_narrators_seat_gets_it_back(project, narrator_scene, berto):
    stored = json.loads(project.scene_path(narrator_scene).read_text(encoding="utf-8"))
    stored["turn_order"], stored["turn_index"] = ["lia", berto], 1

    restored = Session.model_validate(stored)

    assert restored.turn_order == [NARRATOR_SEAT, "lia", berto] and restored.current_seat() == berto


def test_the_narrators_model_never_replies_when_the_narrator_is_played(project, narrator_scene, berto):
    scene = write(project, narrator_scene, "*La locanda è piena di fumo.*")
    ada = project.create_cast_card(scene.cards, "# Ada\n\nUna mercante.").id
    endpoints = routes(project, Players())
    refused = [
        lambda: endpoints["/api/sessions/{session_id}/out-of-game"](
            scene.id, OutOfGameTurn(content="Domanda.", expected_message_count=1)),
        lambda: endpoints["/api/sessions/{session_id}/characters"](
            scene.id, SceneCharacters(characters=[ada], expected_message_count=1)),
        lambda: endpoints["/api/sessions/{session_id}/characters/{character}/exit"](
            scene.id, "lia", SceneExit(expected_message_count=1)),
    ]
    for call in refused:
        with pytest.raises(AppError) as error:
            call()
        assert error.value.key == "error.turns.narrator_played"
    with pytest.raises(AppError) as regenerate:
        endpoints["/api/sessions/{session_id}/regenerate"](scene.id, Regeneration(expected_message_count=1))
    assert regenerate.value.key == "error.turns.written"
    left = endpoints["/api/sessions/{session_id}/characters/{character}/exit"](
        scene.id, "lia", SceneExit(expected_message_count=1, message=0))
    assert left.character_exits == {"lia": 1}


def test_the_written_opening_can_be_edited_and_deleted(project, narrator_scene, berto):
    scene = write(project, narrator_scene, "*La locanda è piena di fumo.*")
    endpoints = routes(project)
    edited = endpoints["/api/sessions/{session_id}/reply"](
        scene.id, ReplyEdit(expected_message_count=1, content="*La locanda è vuota.*"))
    assert edited.messages[0].content == "*La locanda è vuota.*"

    emptied = endpoints["/api/sessions/{session_id}/last-message/delete"](scene.id, MessageDeletion(expected_message_count=1))

    assert emptied.messages == [] and emptied.current_seat() == NARRATOR_SEAT
    assert emptied.characters == ["lia", berto] and emptied.opening_notes is not None


def test_deleting_a_written_narrator_turn_takes_its_hidden_request_too(project, narrator_scene):
    scene = write(project, narrator_scene, "*Fumo.*")
    scene = routes(project)["/api/sessions/{session_id}/turns/move"](
        scene.id, TurnMove(expected_message_count=1, action="skip"))
    scene = routes(project)["/api/sessions/{session_id}/turns/move"](
        scene.id, TurnMove(expected_message_count=1, action="skip"))
    scene = write(project, scene, "*Un tuono.*")
    assert len(scene.messages) == 3

    updated = routes(project)["/api/sessions/{session_id}/last-message/delete"](
        scene.id, MessageDeletion(expected_message_count=3))

    assert len(updated.messages) == 1 and updated.current_seat() == NARRATOR_SEAT


def test_an_npc_tells_its_own_entrance_and_whoever_plays_keeps_the_turn(project, narrator_scene, berto):
    scene = write(project, narrator_scene, "*La locanda è piena di fumo.*")
    ada = project.create_cast_card(scene.cards, "# Ada\n\nUna mercante.").id
    players = Players("[PASSA] Spingo la porta e scuoto la pioggia dal mantello.")
    enter = routes(project, players)["/api/sessions/{session_id}/characters"]

    updated = Session.model_validate(drain(enter(
        scene.id, SceneCharacters(characters=[ada], expected_message_count=1, own_turn=True),
    ))[-1]["session"])

    request, reply = updated.messages[-2:]
    assert request.turn_request and request.opening_pass
    assert (reply.author, reply.passed, reply.content) == (ada, False, "Spingo la porta e scuoto la pioggia dal mantello.")
    assert updated.character_starts[ada] == 2 and updated.current_seat() == "lia"
    assert updated.turn_order == [NARRATOR_SEAT, "lia", ada, berto]
    last = players.requests[0][-1]["content"]
    assert prompt_rules("turn_entering", "it", name="Ada") in last
    assert "*La locanda è piena di fumo.*" not in json.dumps(players.requests[0], ensure_ascii=False)

    emptied = routes(project)["/api/sessions/{session_id}/last-message/delete"](
        updated.id, MessageDeletion(expected_message_count=3))
    assert ada not in emptied.characters and ada not in emptied.turn_order


def test_the_memory_analysis_names_the_character_recalling_in_the_prompt_language(project, turns_scene):
    turns_scene.messages.append(Message(role="assistant", content="I sit by the fire.", author="lia"))
    project.save(turns_scene)
    requests = []

    class Provider:
        def structured_chat(self, messages, schema):
            requests.append(json.dumps(messages, ensure_ascii=False))
            return ChatResult(content='{"memories":[]}')

    analyze_scene_memories(
        project, turns_scene.id, Settings.read(project.settings_path).memory, lambda _profile: Provider(),
        language="en", character="lia",
    )

    assert '\\"Lia (you)\\"' in requests[0] and "questo PNG" not in requests[0]


def test_a_scene_exports_as_a_transcript_to_read(project, turns_scene, berto):
    play = routes(project, Players("«Chi va là?»"))["/api/sessions/{session_id}/turns/play"]
    drain(play(turns_scene.id, TurnPlay(expected_message_count=1)))

    response = routes(project)["/api/sessions/{session_id}/export"](turns_scene.id)

    text = response.body.decode("utf-8")
    assert response.headers["content-disposition"].endswith(f'-{turns_scene.id[:8]}.md"')
    assert text.startswith("# Valdombra\n") and "**Narratore**" in text and "**Lia**\n\n«Chi va là?»" in text
    assert "Berto" in text.splitlines()[2]
    assert not any(message.content in text for message in project.read(turns_scene.id).messages if message.turn_request)


def test_the_scene_direction_reaches_every_turn_until_cleared(project, turns_scene):
    set_direction = routes(project)["/api/sessions/{session_id}/direction"]
    scene = set_direction(turns_scene.id, SceneDirectionChange(expected_message_count=1, direction="Si parla solo di lavoro."))
    players = Players("*Il fuoco crepita.*", "«Il ferro è pronto.»", "*Piove.*")
    play = routes(project, players)["/api/sessions/{session_id}/turns/play"]

    scene = Session.model_validate(drain(play(scene.id, TurnPlay(expected_message_count=1)))[-1]["session"])
    scene = Session.model_validate(drain(play(scene.id, TurnPlay(
        expected_message_count=len(scene.messages), direction="Lia sorride.",
    )))[-1]["session"])

    narrator_request, lia_request = (request[-1]["content"] for request in players.requests)
    assert "Si parla solo di lavoro." in narrator_request
    assert lia_request.index("Si parla solo di lavoro.") < lia_request.index("Lia sorride.")

    scene = set_direction(scene.id, SceneDirectionChange(expected_message_count=len(scene.messages)))
    assert scene.scene_direction == ""


def test_who_is_here_says_when_and_where_they_last_met(project, campaign, berto):
    earlier = project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", characters=["lia", berto], played=PLAYED,
    ))
    project.end_scene(earlier.id, TimeAdvance(kind="giorni", days=3, moment="sera"))
    scene = project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", characters=["lia", berto], played=PLAYED,
    ))

    here, _used = who_is_here(project, scene, "lia", "it")

    place = project.scene_location_name(earlier)
    assert "## Berto\n" in here and f"L'ultima volta che vi siete visti: 3 giorni fa, {place}." in here
    # The character played was in the earlier scene too.
    assert here.count(f"3 giorni fa, {place}") == 2


@pytest.mark.parametrize(("days", "moment", "said"), [
    (0, "sera", "oggi, sera"), (1, "notte", "ieri, notte"), (4, "mattina", "4 giorni fa"),
    (9, "mattina", "una settimana fa"), (20, "mattina", "2 settimane fa"), (40, "mattina", "un mese fa"),
    (400, "mattina", "un anno fa"),
])
def test_memories_say_how_long_ago_they_happened(days, moment, said):
    today = StoryDate().advance(400, "sera")
    happened = today.advance(-days, moment)
    entry = MemoryEntry(id="m", text="Berto mi ha offerto da bere", source="vissuto in prima persona",
                        evidence=[], session="s", message_numbers=[1], status="approved", story_date=happened)
    assert time_ago(happened, today, "it") == said
    assert f"({said}) Berto mi ha offerto da bere." in memory_markdown("Lia", [], [entry], "it", today)
    assert "(" not in memory_markdown("Lia", [], [entry], "it").split("## Ricordi", 1)[1]
