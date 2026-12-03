import json

import pytest
from pydantic import ValidationError

from app.campaign.checkpoints import list_checkpoints, load_checkpoint
from app.campaign.routes import EndSceneProgress, TimeProgress
from app.core.models import (
    MAX_SCENE_NPCS,
    Campaign,
    CampaignRequest,
    Message,
    SceneClosed,
    SceneCompaction,
    SceneSelection,
    SceneStillOpen,
    Session,
    StoryDateTaken,
    TimeAdvance,
)
from app.core.prompts import prompt_text
from app.core.story_time import StoryDate
from app.i18n import AppError
from app.llm.provider import ChatResult, ProviderError, Settings
from app.main import RevalidatedStaticFiles, create_app
from app.memories.analysis import analysis_messages
from app.memories.archive import read_memories
from app.memories.routes import memories_router
from app.paths import FRONTEND_DIR
from app.scenes.routes import PlayerTurn, Regeneration, SceneCharacters, SceneExit
from app.world.knowledge import known_reputation, public_face
from app.world.state import ManualFact, read_world, world_messages
from tests.conftest import all_routes, drain


pytestmark = pytest.mark.usefixtures("italian")
def routes(project, provider=None):
    app = create_app(project.root, lambda _profile: provider)
    return {route.path: route.endpoint for route in all_routes(app) if hasattr(route, "endpoint")}


def test_scene_starts_at_the_campaign_date(project, campaign):
    scene = project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", character="lia", time_note="Sono passate tre settimane.",
    ))
    assert scene.date == StoryDate(day=1, moment="mattina")
    assert "# Momento della storia\nAnno 1, primavera, giorno 1, mattina. Prima di questa scena: Sono passate tre settimane." in (
        project.prompt(scene, "it")
    )


def test_custom_location_lives_in_the_scene_and_its_checkpoint(project, campaign):
    requests = []

    class Narrator:
        def chat(self, messages):
            requests.append(messages)
            return "*Una candela arde accanto al portone.*"

    places = project.worlds()[0].locations
    custom = {"name": "Casa di Ada", "introduction": "Una candela arde vicino all'ingresso.\nFuori piove."}
    selection = SceneSelection(campaign=campaign.id, custom_location=custom, characters=["lia"])
    scene = routes(project, Narrator())["/api/sessions"](selection)

    assert scene.location is None
    assert custom["name"] in requests[0][0]["content"]
    assert custom["introduction"] in requests[0][-1]["content"]
    assert project.worlds()[0].locations == places
    summary, = project.summaries()
    assert summary.custom_location == selection.custom_location
    stored = project.read(scene.id)
    analysis = world_messages(project, stored, read_world(project, stored), 0, 1, language="it")
    assert json.loads(analysis[-1]["content"])["scene_location"] == custom["name"]
    checkpoint, = list_checkpoints(project, campaign)
    loaded = load_checkpoint(project, campaign, checkpoint.id)
    assert loaded.session.custom_location == selection.custom_location


@pytest.mark.parametrize("selection", [
    {},
    {"location": "valdombra", "custom_location": {"name": "Casa di Ada", "introduction": "Un portone."}},
    {"custom_location": {"name": "Casa di Ada", "introduction": "  "}},
])
def test_scene_requires_exactly_one_valid_location(campaign, selection):
    with pytest.raises(ValidationError):
        SceneSelection(campaign=campaign.id, **selection)


@pytest.mark.parametrize("characters", [[], ["lia"], ["berto", "lia"]])
def test_scene_opening_uses_the_selected_cast(project, campaign, characters):
    project.create_cast_card(campaign.cards, "characters", "# Berto\n\nIl locandiere.")
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=characters))
    prompt = project.prompt(scene, "it")
    assert ("# Lia" in prompt) == ("lia" in characters)
    assert ("# Berto" in prompt) == ("berto" in characters)
    summary, = project.summaries()
    assert summary.character == (characters[0] if characters else None)
    assert summary.characters == characters
    assert summary.character_starts == dict.fromkeys(characters, 0)


def test_single_character_saves_still_load(project, make_scene):
    scene = make_scene([])
    project.scene_path(scene).write_text(scene.model_dump_json(exclude={"characters", "character_starts"}))
    loaded = project.read(scene.id)
    assert loaded.characters == ["lia"] and loaded.character_starts == {"lia": 0}


def test_attaching_a_character_keeps_the_transcript_and_rejects_invalid_requests(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Berto ascolta da un tavolo vicino.")])
    project.create_cast_card(scene.cards, "characters", "# Berto\n\nIl locandiere.")
    endpoints = routes(project)
    add = endpoints["/api/sessions/{session_id}/characters"]
    notes = endpoints["/api/sessions/{session_id}/character"]
    count = len(scene.messages)
    with pytest.raises(AppError) as stale:
        add(scene.id, SceneCharacters(characters=["berto"], start=2, expected_message_count=count + 1))
    assert stale.value.status_code == 409
    with pytest.raises(AppError) as replaced:
        add(scene.id, SceneCharacters(
            characters=["berto"], start=2, expected_message_count=count, expected_start_content="Un'altra risposta.",
        ))
    assert replaced.value.status_code == 409 and project.read(scene.id) == scene
    with pytest.raises(AppError) as outside:
        add(scene.id, SceneCharacters(characters=["berto"], start=count, expected_message_count=count))
    assert outside.value.status_code == 422
    with pytest.raises(AppError) as absent:
        notes(scene.id, "berto")
    assert absent.value.status_code == 404

    updated = add(scene.id, SceneCharacters(
        characters=["berto"], start=2, expected_message_count=count, expected_start_content=scene.messages[-1].content,
    ))
    assert updated == project.read(scene.id)
    assert updated.character_starts == {"lia": 0, "berto": 2}
    assert updated.messages == scene.messages
    history = updated.model_copy(update={"messages": updated.messages[:-2]})
    assert "Berto: è presente dalla risposta che stai per scrivere e non ha sentito" in project.prompt(history, "it")
    assert notes(scene.id, "berto").sheet == "Il locandiere."
    with pytest.raises(AppError) as duplicate:
        add(scene.id, SceneCharacters(characters=["berto"], expected_message_count=count))
    assert duplicate.value.status_code == 409


def test_group_entrance_brings_the_characters_in_together(project, make_scene):
    scene = make_scene([])
    for card in ("# Berto\n\nIl locandiere.", "# Ugo\n\nIl servo.", "# Mara\n\nLa regina.", "# Nilo\n\nIl re."):
        project.create_cast_card(scene.cards, "characters", card)

    class Narrator:
        requests = []

        def chat_with_usage(self, messages):
            self.requests.append(messages)
            return ChatResult(content="Entrano insieme.", done_reason="stop")

    narrator = Narrator()
    endpoints = routes(project, narrator)
    add = endpoints["/api/sessions/{session_id}/characters"]
    present = add(scene.id, SceneCharacters(characters=["berto", "ugo"], start=0, expected_message_count=1))
    assert present.character_starts == {"lia": 0, "berto": 0, "ugo": 0}
    drain(endpoints["/api/sessions/{session_id}/turn"](scene.id, PlayerTurn(content="Saluto tutti.")))

    updated = Session.model_validate(drain(add(scene.id, SceneCharacters(
        characters=["mara", "nilo"], expected_message_count=3,
    )))[-1]["session"])
    assert updated.messages[-2].character_intros == ["mara", "nilo"]
    assert updated.messages[-2].content == "Richiesta fuori gioco: fai entrare in scena Mara e Nilo."
    assert updated.character_starts == {"lia": 0, "berto": 0, "ugo": 0, "mara": 4, "nilo": 4}
    system = narrator.requests[-1][0]["content"]
    assert "Fai entrare in scena adesso Mara e Nilo." in system and "Presentali insieme" in system
    assert "Mara: finora assente, deve entrare in scena nella prossima risposta." in system


def test_entrance_after_player_action_is_part_of_one_retryable_story_turn(project, make_scene):
    scene = make_scene([])
    project.create_cast_card(scene.cards, "characters", "# Berto\n\nIl locandiere.")

    class Narrator:
        requests = []

        def chat_with_usage(self, messages):
            self.requests.append(messages)
            return ChatResult(content="La porta si apre e Berto entra.", done_reason="stop")

    narrator = Narrator()
    endpoints = routes(project, narrator)
    play = endpoints["/api/sessions/{session_id}/turn"]
    count = len(scene.messages)
    request = PlayerTurn(content="Apro il libro.", character_intros=["berto"], expected_message_count=count)

    canceled = play(scene.id, request)
    endpoints["/api/sessions/{session_id}/stop"](scene.id)
    assert all("session" not in event for event in drain(canceled))
    assert project.read(scene.id) == scene

    updated = Session.model_validate(drain(play(scene.id, request))[-1]["session"])
    assert updated == project.read(scene.id)
    assert len(updated.messages) == count + 2
    assert updated.messages[-2].in_story and updated.messages[-2].character_intros == ["berto"]
    assert updated.character_starts == {"lia": 0, "berto": count + 1}
    system = narrator.requests[-1][0]["content"]
    assert "Rispondi prima all'azione del giocatore" in system and "fai entrare in scena Berto." in system
    assert narrator.requests[-1][-1] == {"role": "user", "content": "Apro il libro."}

    regenerated = Session.model_validate(drain(endpoints["/api/sessions/{session_id}/regenerate"](
        scene.id, Regeneration(expected_message_count=count + 2, content="Poso il libro sul tavolo."),
    ))[-1]["session"])
    assert regenerated.character_starts == updated.character_starts
    assert regenerated.messages[-2].character_intros == ["berto"]
    assert regenerated.messages[-2].content == "Poso il libro sul tavolo."
    assert "fai entrare in scena Berto." in narrator.requests[-1][0]["content"]


def test_exit_stops_memories_and_allows_a_return_once_analyzed(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Lia annuisce ed esce dalla sala."), ("Resto solo.", "La sala è silenziosa.")])

    class Memory:
        requests = []

        def structured_chat(self, messages, schema):
            self.requests.append(messages)
            return ChatResult(content=json.dumps({key: [] for key in schema["properties"]}), done_reason="stop")

    memory = Memory()
    endpoints = routes(project, memory)
    leave = endpoints["/api/sessions/{session_id}/characters/{character}/exit"]
    count = len(scene.messages)
    with pytest.raises(AppError) as player_message:
        leave(scene.id, "lia", SceneExit(message=1, expected_message_count=count))
    assert player_message.value.status_code == 422

    updated = leave(scene.id, "lia", SceneExit(message=2, expected_message_count=count))
    assert updated.character_exits == {"lia": 3} and updated.present_characters() == []
    prompt = project.prompt(updated, "it")
    assert "Lia: ha lasciato la scena al messaggio 3, «Lia annuisce ed esce dalla sala.»" in prompt
    assert "# PNG principale" not in prompt
    with pytest.raises(AppError) as again:
        leave(scene.id, "lia", SceneExit(message=4, expected_message_count=count))
    assert again.value.status_code == 409

    add = endpoints["/api/sessions/{session_id}/characters"]
    with pytest.raises(AppError) as pending:
        add(scene.id, SceneCharacters(characters=["lia"], start=4, expected_message_count=count))
    assert pending.value.status_code == 409

    memories = memories_router(project, lambda: Settings.read(project.settings_path), lambda _profile: memory)
    analyze = next(route.endpoint for route in memories.routes
                   if route.path == "/api/sessions/{session_id}/memories/analyze")
    analyze(scene.id, "lia")
    assert read_memories(project, project.read(scene.id), "lia").analyzed_messages == 3
    assert not any("Resto solo." in message["content"] for request in memory.requests for message in request)
    back = add(scene.id, SceneCharacters(characters=["lia"], start=4, expected_message_count=count))
    assert back.character_exits == {} and back.character_starts == {"lia": 4}


def test_narrated_exit_records_the_exit_on_the_reply(project, make_scene):
    scene = make_scene([("Saluto Lia.", "Lia sorride.")])

    class Narrator:
        requests = []

        def chat_with_usage(self, messages):
            self.requests.append(messages)
            return ChatResult(content="Lia si congeda e se ne va.", done_reason="stop")

    narrator = Narrator()
    endpoints = routes(project, narrator)
    leave = endpoints["/api/sessions/{session_id}/characters/{character}/exit"]
    count = len(scene.messages)
    updated = Session.model_validate(drain(leave(scene.id, "lia", SceneExit(expected_message_count=count)))[-1]["session"])
    assert updated == project.read(scene.id)
    assert updated.messages[-2].character_outros == ["lia"]
    assert updated.messages[-2].content == "Richiesta fuori gioco: fai uscire di scena Lia."
    assert updated.character_exits == {"lia": count + 2} and updated.present_characters() == []
    system = narrator.requests[-1][0]["content"]
    assert "Fai uscire di scena adesso Lia." in system
    assert "Lia: è in scena e deve lasciarla nella prossima risposta." in system
    assert "Lia: ha lasciato la scena al messaggio" in project.prompt(updated, "it")

    regenerated = Session.model_validate(drain(endpoints["/api/sessions/{session_id}/regenerate"](
        scene.id, Regeneration(expected_message_count=len(updated.messages)),
    ))[-1]["session"])
    assert regenerated.character_exits == {"lia": count + 2}
    assert "Fai uscire di scena adesso Lia." in narrator.requests[-1][0]["content"]


def test_saved_single_entrances_still_load():
    message = Message.model_validate({"role": "user", "content": "x", "opening_pass": True, "character_intro": "berto"})
    assert message.character_intros == ["berto"]


def test_entrance_stream_saves_presence_atomically_and_can_be_regenerated(project, make_scene, monkeypatch):
    scene = make_scene([("Parlo a Lia.", "Lia ascolta."), ("Mi guardo intorno.", "La sala è quasi vuota.")])
    project.create_cast_card(scene.cards, "characters", "# Berto\n\nIl locandiere.")

    class Narrator:
        requests = []

        def chat_with_usage(self, messages):
            self.requests.append(messages)
            if len(self.requests) == 1:
                raise ProviderError("error.reply.empty")
            if len(self.requests) == 2:
                return ChatResult(content="Berto compare", done_reason="length")
            return ChatResult(content="Berto compare sulla soglia.", done_reason="stop")

        def structured_chat(self, _messages, schema):
            return ChatResult(content=json.dumps({key: [] for key in schema["properties"]}), done_reason="stop")

    narrator = Narrator()
    endpoints = routes(project, narrator)
    add = endpoints["/api/sessions/{session_id}/characters"]
    regenerate = endpoints["/api/sessions/{session_id}/regenerate"]
    count = len(scene.messages)
    request = SceneCharacters(characters=["berto"], expected_message_count=count)
    assert "error" in drain(add(scene.id, request))[-1]
    assert project.read(scene.id) == scene
    assert "error" in drain(add(scene.id, request))[-1]
    assert project.read(scene.id) == scene
    canceled = add(scene.id, request)
    endpoints["/api/sessions/{session_id}/stop"](scene.id)
    assert all("session" not in event for event in drain(canceled))
    assert project.read(scene.id) == scene

    updated = Session.model_validate(drain(add(scene.id, request))[-1]["session"])
    assert updated == project.read(scene.id)
    assert updated.character_starts == {"lia": 0, "berto": count + 1}
    assert updated.messages[-2].opening_pass and updated.messages[-2].character_intros == ["berto"]
    assert updated.messages[-1].content == "Berto compare sulla soglia."
    system = narrator.requests[-1][0]["content"]
    assert "Fai entrare in scena adesso Berto." in system and "Lascia al giocatore le azioni" in system

    with pytest.raises(AppError) as changed:
        regenerate(scene.id, Regeneration(expected_message_count=count + 2, content="Faccio entrare Berto."))
    assert changed.value.status_code == 409
    monkeypatch.setattr("app.scenes.routes.needs_compaction", lambda *_args: True)
    updated = Session.model_validate(drain(regenerate(scene.id, Regeneration(expected_message_count=count + 2)))[-1]["session"])
    assert "Fai entrare in scena adesso Berto." in narrator.requests[-1][0]["content"]
    assert updated.messages[-2].character_intros == ["berto"]
    assert read_memories(project, updated, "lia").analyzed_messages == count
    assert read_memories(project, updated, "berto").analyzed_messages == 0
    assert read_world(project, updated).analyzed[scene.id] == count

    updated.compaction = SceneCompaction(summary="Berto è arrivato dopo una conversazione con Lia.", compacted_messages=count + 2)
    project.save(updated)
    compacted_prompt = project.prompt(project.read(scene.id), "it")
    assert f"Berto: è presente dal messaggio {count + 2}" in compacted_prompt
    assert "Era assente prima" in compacted_prompt


@pytest.mark.parametrize(("advance", "date"), [
    (TimeAdvance(kind="stesso_giorno", moment="sera"), StoryDate(day=1, moment="sera")),
    (TimeAdvance(kind="giorni", days=3, moment="alba"), StoryDate(day=4, moment="alba")),
])
def test_ending_a_scene_closes_it_and_moves_the_date(project, make_scene, advance, date):
    scene = make_scene([])
    session, campaign = project.end_scene(scene.id, advance)
    assert session.closed and campaign.date == date
    assert project.campaign(campaign.id).date == date
    with pytest.raises(SceneClosed):
        project.end_scene(scene.id, advance)


def test_scenes_of_a_campaign_never_share_a_story_date(project, campaign):
    selection = SceneSelection(campaign=campaign.id, location="valdombra", character="lia")
    first = project.create(selection)
    _closed, advanced = project.end_scene(first.id, TimeAdvance(kind="stesso_giorno", moment="sera"))
    advanced.date = first.date
    project.save_campaign(advanced)
    with pytest.raises(StoryDateTaken, match=r"day 1, morning.*Use “End scene”"):
        project.create(selection)
    advanced.date = StoryDate(moment="sera")
    project.save_campaign(advanced)
    assert project.create(selection).date == StoryDate(day=1, moment="sera")


def test_a_campaign_has_one_open_scene_at_a_time(project, campaign):
    selection = SceneSelection(campaign=campaign.id, location="valdombra", character="lia")
    first = project.create(selection)
    campaign.date = campaign.date.advance(1, "mattina")
    project.save_campaign(campaign)
    with pytest.raises(SceneStillOpen, match="“Lia · Valdombra” is still open"):
        project.create(selection)
    other = project.create_campaign(CampaignRequest(name="Altra", world=campaign.world, player=campaign.player))
    assert project.create(selection.model_copy(update={"campaign": other.id}))
    project.end_scene(first.id, TimeAdvance(kind="giorni"))
    assert not project.create(selection).closed


def test_same_day_must_move_forward(project, campaign, make_scene):
    scene = make_scene([])
    with pytest.raises(AppError):
        project.end_scene(scene.id, TimeAdvance(kind="stesso_giorno", moment="alba"))
    assert not project.read(scene.id).closed


def test_closed_scene_refuses_turns(project, make_scene):
    scene = make_scene([])
    endpoints = routes(project)
    ended = endpoints["/api/sessions/{session_id}/end"](scene.id, EndSceneProgress(kind="giorni"))
    assert ended.session.closed
    with pytest.raises(AppError) as error:
        endpoints["/api/sessions/{session_id}/turn"](scene.id, PlayerTurn(content="Saluto Lia."))
    assert error.value.status_code == 409
    with pytest.raises(AppError) as error:
        endpoints["/api/sessions/{session_id}/end"](scene.id, EndSceneProgress(kind="giorni"))
    assert error.value.status_code == 409


def test_campaign_date_can_be_corrected(project, campaign):
    updated = routes(project)["/api/campaigns/{campaign_id}/date"](campaign.id, StoryDate(day=2, moment="sera"))
    assert project.campaign(campaign.id).date == updated.date == StoryDate(day=2, moment="sera")


@pytest.mark.parametrize(("start", "days", "expected"), [
    (StoryDate(day=30), 1, StoryDate(season="estate")),
    (StoryDate(season="inverno", day=30), 1, StoryDate(year=2)),
    (StoryDate(season="estate", day=15), 260, StoryDate(year=3, season="autunno", day=5)),
])
def test_time_jumps_cross_seasons_and_years(start, days, expected):
    assert TimeAdvance(kind="giorni", days=days).apply(start) == expected


def test_legacy_campaign_reads_cumulative_days(project, campaign):
    data = campaign.model_dump(mode="json", exclude={"start_season", "weather_seed"})
    data["date"] = {"day": 121, "moment": "sera"}
    loaded = Campaign.model_validate(data)
    assert loaded.start_season == "primavera"
    assert loaded.date == StoryDate(year=2, moment="sera")


def test_narrator_adapts_opening_before_first_action_and_weather_survives_loading(project, campaign):
    class Narrator:
        def __init__(self):
            self.requests = []

        def chat(self, messages):
            self.requests.append(messages)
            if len(self.requests) == 1:
                raise ProviderError("error.ollama.request_failed", reason="Connection refused")
            return "*Lia è di guardia sotto il portico.*"

    narrator = Narrator()
    endpoints = routes(project, narrator)
    created = endpoints["/api/campaigns"](CampaignRequest(
        name="D'inverno", world=campaign.world, player=campaign.player, start_season="inverno",
    ))
    day = StoryDate(season="inverno")
    assert created.date == day
    selection = SceneSelection(campaign=created.id, location="valdombra", character="lia")
    with pytest.raises(ProviderError):
        endpoints["/api/sessions"](selection)
    assert project.summaries() == [] and list_checkpoints(project, created) == []

    opening = project.location_dir(campaign.world).joinpath("valdombra", "opening.md").read_text().strip()
    scene = endpoints["/api/sessions"](selection)
    system, base = narrator.requests[-1]
    assert scene.weather == created.weather(day)
    assert day.label() in system["content"] and scene.weather.label() in system["content"]
    assert opening in base["content"]
    assert [(message.role, message.content) for message in project.read(scene.id).messages] == [
        ("assistant", "*Lia è di guardia sotto il portico.*"),
    ]
    # A scene written before the subtitle showed weather still gets the original daily draw.
    project.scene_path(scene).write_text(scene.model_dump_json(exclude={"weather"}))
    assert endpoints["/api/sessions/{session_id}"](scene.id).weather == scene.weather
    checkpoint, = list_checkpoints(project, created)
    loaded = load_checkpoint(project, created, checkpoint.id)
    assert loaded.campaign.weather(day) == loaded.campaign.weather(day.advance(0, "sera")) == created.weather(day)
    ended = endpoints["/api/sessions/{session_id}/end"](scene.id, EndSceneProgress(kind="giorni", days=10))
    moved = endpoints["/api/sessions/{session_id}/time"](scene.id, TimeProgress(kind="giorni", days=20))
    assert moved.session == ended.session and moved.campaign.date == StoryDate(year=2)
    later = endpoints["/api/sessions"](selection)
    assert later.weather == moved.campaign.weather(moved.campaign.date)
    assert later.weather.label() in project.prompt(later, "it")


def test_opening_gives_the_selected_location_priority_over_the_previous_scene(project, campaign):
    previous = project.create(SceneSelection(
        campaign=campaign.id, custom_location={"name": "Biblioteca reale", "introduction": "Un tavolo tra gli scaffali."},
    ))
    previous_position = f"{project.player_name(previous)} si trova nella Biblioteca reale."
    requests = []

    class Narrator:
        def chat(self, messages):
            requests.append(messages)
            return "*La luce attraversa il portico.*"

    endpoints = routes(project, Narrator())
    endpoints["/api/sessions/{session_id}/world/facts/manual"](
        previous.id, ManualFact(kind="character", subject=project.player_name(previous), text=previous_position),
    )
    project.end_scene(previous.id, TimeAdvance(kind="stesso_giorno", moment="sera"))
    scene = endpoints["/api/sessions"](SceneSelection(campaign=campaign.id, location="valdombra"))

    (system, request), = requests
    selected = project.scene_location_name(scene)
    assert scene.location == "valdombra" and scene.custom_location is None
    assert previous_position in system["content"]
    assert "quella posizione\nvale per ciò che è successo prima dell'apertura" in system["content"]
    assert request["content"].startswith(f"# Luogo scelto per questa apertura\n{selected}\n\n")


def test_static_scripts_are_revalidated_on_every_load():
    path = FRONTEND_DIR / "js" / "app.js"
    response = RevalidatedStaticFiles(directory=FRONTEND_DIR).file_response(
        path, path.stat(), {"type": "http", "method": "GET", "headers": []},
    )
    assert response.headers["cache-control"] == "no-cache"


def test_player_reputation_reaches_the_narrator_and_the_memory_analysis(project, campaign):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))
    assert "# Reputazione del personaggio del giocatore" not in project.prompt(scene, "it")
    reputation = "A corte tutti sanno che è il consigliere del re."
    card = project.card_path(scene.cards, "players", scene.player)
    card.write_text(f"---\nreputation:\n  - place: everywhere\n    text: {reputation}\n---\n\n{card.read_text()}")
    prompt = project.prompt(scene, "it")
    assert f"{prompt_text('player.reputation', 'it')}\n\nOvunque: {reputation}" in prompt
    lia = public_face(project, scene.cards, "characters", "lia")
    messages = analysis_messages(
        scene, "Lia", [], 0, 1, 0, instructions="Estrai", language="it", player_name="Viandante",
        player_reputation=known_reputation(project, scene.cards, lia, scene.player),
    )
    assert json.loads(messages[1]["content"])["player_reputation"] == reputation


def test_a_scene_holds_a_limited_number_of_npcs(project, campaign, make_scene):
    cast = [project.create_cast_card(campaign.cards, "characters", f"# Png {number}\n\nUn abitante.").id
            for number in range(MAX_SCENE_NPCS)]
    with pytest.raises(AppError) as refused:
        project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia", *cast]))
    assert refused.value.key == "error.scene.too_many_npcs"

    scene = make_scene([("Saluto.", "*Il ponte è affollato.*")])
    add = routes(project)["/api/sessions/{session_id}/characters"]
    count = len(scene.messages)
    with pytest.raises(AppError) as refused:
        add(scene.id, SceneCharacters(characters=cast, start=0, expected_message_count=count))
    assert refused.value.key == "error.scene.too_many_npcs"
    full = add(scene.id, SceneCharacters(characters=cast[:-1], start=0, expected_message_count=count))
    assert len(full.characters) == MAX_SCENE_NPCS

    # An exit frees no place, but whoever left can come back.
    full.remove_character("lia", 2)
    project.save(full)
    with pytest.raises(AppError) as refused:
        add(scene.id, SceneCharacters(characters=cast[-1:], start=2, expected_message_count=count))
    assert refused.value.key == "error.scene.too_many_npcs"
    with pytest.raises(AppError) as returning:
        add(scene.id, SceneCharacters(characters=["lia"], start=2, expected_message_count=count))
    assert returning.value.key == "error.scene.exit_memories_pending"
