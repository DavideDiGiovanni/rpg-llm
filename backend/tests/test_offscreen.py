import pytest

from app.campaign.checkpoints import list_checkpoints, load_checkpoint
from app.campaign.routes import CampaignTime, EndSceneProgress, OffscreenSetting, TimeProgress
from app.core.models import NARRATOR_SEAT, OpeningAction, SceneSelection, SceneStillOpen, TimeAdvance
from app.core.storage import Project
from app.core.story_time import StoryDate
from app.i18n import AppError
from app.llm.provider import ChatResult, ProviderError, Settings
from app.llm.structured import STRUCTURED_OUTPUT_LIMIT
from app.main import create_app
from app.memories.archive import read_scene_archive
from app.memories.profiles import unread
from app.world.offscreen import (
    Follow,
    OffscreenAction,
    OffscreenPlan,
    OffscreenRequest,
    apply_offscreen,
    propose_offscreen,
)
from app.world.state import facts_in_force, read_scene_world
from tests.conftest import JsonProvider, all_routes


pytestmark = pytest.mark.usefixtures("italian")
# A scene with an ending, so that its question, number 1, is there to follow.
TURNS = [("Ciao.", "*Lia annuisce.*")]


def plan_provider(actions):
    return JsonProvider({"actions": actions})


def routes(project, provider=None):
    app = create_app(project.root, lambda _profile: provider)
    return {route.path: route.endpoint for route in all_routes(app) if hasattr(route, "endpoint")}


def action(who, text, situation="", **extra):
    return {"who": who, "text": text, "known_by": "public", "situation": situation,
            "follows": [{"question": 1, "outcome": "advanced"}], **extra}


def test_time_does_not_pass_while_a_scene_is_open(project, campaign, make_scene):
    scene = make_scene([])
    with pytest.raises(AppError) as error:
        routes(project)["/api/sessions/{session_id}/time"](scene.id, TimeProgress(kind="giorni"))
    assert error.value.key == "error.time.scene_open"
    assert project.read(scene.id) == scene and project.campaign(campaign.id).date == campaign.date


def test_the_model_proposes_within_the_limit_of_the_time_passed(project, make_scene):
    scene = make_scene(TURNS)
    project.end_scene(scene.id, TimeAdvance(kind="stesso_giorno", moment="sera"))
    provider = plan_provider([
        action(who, f"{who} ha fatto la ronda numero {number}.") for number in range(3) for who in ("Lia", "Viandante")
    ])
    game = Settings.read(project.settings_path).game
    plan = propose_offscreen(
        project, project.read(scene.id), OffscreenRequest(since=StoryDate()), game, lambda _profile: provider,
        language="it",
    )
    assert len(plan.actions) == 2 and provider.requests[0]["max_actions"] == 2
    plan = propose_offscreen(
        project, project.read(scene.id), OffscreenRequest(since=StoryDate(), note="Il viandante dorme."),
        game, lambda _profile: provider, language="it",
    )
    # One action each on the same day, even with a note.
    assert [action.who for action in plan.actions] == ["Lia", "Viandante"]
    request = provider.requests[1]
    assert request["max_actions"] == 8 and request["max_actions_per_character"] == 1
    assert request["player_note"] == {"number": 2, "text": "Il viandante dorme."}
    assert "player_character" not in request
    # The character played acts off screen like the others, first when the note names them.
    assert [character["name"] for character in request["characters"]] == ["Viandante", "Lia"]
    assert provider.schemas[1]["$defs"]["OffscreenAction"]["properties"]["who"]["enum"] == ["Viandante", "Lia"]
    assert (request["since"], request["until"]) == ("Anno 1, primavera, giorno 1, mattina", "Anno 1, primavera, giorno 1, sera")


def test_no_proposal_when_no_time_passed(project, make_scene):
    scene = make_scene([])
    provider = plan_provider([action("Lia", "Lia ha fatto la ronda.")])
    plan = propose_offscreen(project, scene, OffscreenRequest(since=StoryDate()), None, lambda _profile: provider, language="it")
    assert plan.actions == [] and provider.requests == []


def test_offscreen_proposal_uses_elapsed_days_and_weather_across_new_year(project, make_scene):
    scene = make_scene(TURNS)
    campaign = project.campaign(scene.campaign)
    since = StoryDate(season="inverno", day=30, moment="notte")
    campaign.date = since
    project.save_campaign(campaign)
    _, campaign = project.end_scene(scene.id, TimeAdvance(kind="giorni"))
    provider = plan_provider([action("Lia", "Lia ha fatto la ronda.", day=1)])
    game = Settings.read(project.settings_path).game
    plan = propose_offscreen(project, scene, OffscreenRequest(since=since), game, lambda _profile: provider, language="it")
    request, = provider.requests
    assert request["days_passed"] == 1 and request["max_actions"] == 3 and request["scale"] == "micro"
    assert request["until"] == "Anno 2, primavera, giorno 1, mattina"
    assert request["weather_on_arrival"] == campaign.weather(campaign.date).label()
    apply_offscreen(project, scene, plan, language="it")
    assert read_scene_world(project, scene).events[-1].story_date == campaign.date
    assert read_scene_archive(project, scene).entries[-1].story_date == campaign.date



def test_proposing_again_knows_the_dismissed_actions(project, make_scene):
    scene = make_scene(TURNS)
    since = project.campaign(scene.campaign).date
    project.end_scene(scene.id, TimeAdvance(kind="giorni"))
    provider = plan_provider([action("Lia", "Lia ha fatto la ronda.")])
    game = Settings.read(project.settings_path).game
    dismissed = ["Il Viandante ha raccontato a Lia dei sacchi."]
    request = OffscreenRequest(since=since, dismissed=dismissed)
    propose_offscreen(project, scene, request, game, lambda _profile: provider, language="it")
    assert provider.requests[0]["dismissed_actions"] == dismissed
    assert "dismissed_actions" in provider.system_prompts[0]

def test_confirmed_actions_update_the_world_and_the_memories_of_who_acted(project, make_scene):
    scene = make_scene([])
    project.end_scene(scene.id, TimeAdvance(kind="giorni", days=2, moment="mattina"))
    plan = OffscreenPlan(actions=[
        OffscreenAction(**action("Lia", "Lia è tornata a casa del padre.", "Lia è a casa del padre, con il braccio fasciato.")),
        OffscreenAction(**action("Berto", "Berto ha chiuso la locanda per tre giorni.")),
    ])
    result = apply_offscreen(project, project.read(scene.id), plan, language="it")
    assert (result.events, result.memories) == (2, 1)

    world = read_scene_world(project, scene)
    assert [(event.text, event.day, event.origin, event.status) for event in world.events] == [
        ("Lia è tornata a casa del padre.", 3, "offscreen", "approved"),
        ("Berto ha chiuso la locanda per tre giorni.", 3, "offscreen", "approved"),
    ]
    assert [(fact.subject, fact.text) for fact in facts_in_force(world)] == [
        ("Lia", "Lia è a casa del padre, con il braccio fasciato."),
    ]
    memories = read_scene_archive(project, scene)
    assert [(entry.text, entry.day, entry.status, entry.evidence) for entry in memories.entries] == [
        ("Lia è tornata a casa del padre.", 3, "approved", []),
    ]
    assert "Lia è tornata a casa del padre." in (project.npc_campaign_dir(scene) / "memories.md").read_text()

    again = apply_offscreen(project, project.read(scene.id), plan, language="it")
    assert (again.events, again.memories) == (0, 0)


def test_who_acted_off_screen_remembers_it_in_the_first_person_with_its_weight(project, make_scene):
    scene = make_scene(TURNS)
    project.end_scene(scene.id, TimeAdvance(kind="giorni", days=2, moment="mattina"))
    told = OffscreenAction(**action("Lia", "Lia è tornata a casa del padre."),
                           memory="Sono tornata a casa di mio padre e mi ha accolta in silenzio.", intensity="strong")
    plan = OffscreenPlan(actions=[told])

    apply_offscreen(project, project.read(scene.id), plan, language="it")

    entry = read_scene_archive(project, scene).entries[0]
    assert (entry.text, entry.intensity, entry.voice) == (told.memory, "strong", "first")
    assert [event.text for event in read_scene_world(project, scene).events] == [told.text]
    provider = plan_provider([{**action("Lia", "Lia ha fatto la ronda."), "memory": "Ho fatto la ronda.",
                               "intensity": "light"}])
    game = Settings.read(project.settings_path).game
    proposed = propose_offscreen(project, project.read(scene.id), OffscreenRequest(since=StoryDate()), game,
                                 lambda _profile: provider, language="it")
    assert {"memory", "intensity"} <= set(provider.schemas[0]["$defs"]["OffscreenAction"]["required"])
    assert (proposed.actions[0].memory, proposed.actions[0].intensity) == ("Ho fatto la ronda.", "light")


def test_long_offscreen_action_survives_proposal_and_confirmation(project, make_scene):
    scene = make_scene(TURNS)
    project.end_scene(scene.id, TimeAdvance(kind="giorni"))
    text = "Lia ha fatto la ronda".ljust(499, "a") + "."
    situation = "Lia si trova a casa".ljust(799, "a") + "."
    provider = plan_provider([action("Lia", text, situation)])
    game = Settings.read(project.settings_path).game
    plan = propose_offscreen(
        project, project.read(scene.id), OffscreenRequest(since=StoryDate()), game, lambda _profile: provider,
        language="it",
    )
    apply_offscreen(project, project.read(scene.id), plan, language="it")

    world = read_scene_world(project, scene)
    assert world.events[-1].text == text
    assert facts_in_force(world)[0].text == situation
    assert read_scene_archive(project, scene).entries[-1].text == text


def test_a_truncated_proposal_is_asked_again_with_more_output(project, make_scene):
    scene = make_scene(TURNS)
    project.end_scene(scene.id, TimeAdvance(kind="giorni"))
    limits = []

    class Provider(JsonProvider):
        def structured_chat(self, messages, schema):
            limits.append(self.limit)
            if len(limits) == 1:
                return ChatResult(content='{"actions": [', done_reason="length")
            return super().structured_chat(messages, schema)

    def provider_factory(profile):
        provider = Provider({"actions": [action("Lia", "Lia ha fatto la ronda.")]})
        provider.limit = profile.options.num_predict
        return provider

    game = Settings.read(project.settings_path).game
    plan = propose_offscreen(
        project, project.read(scene.id), OffscreenRequest(since=StoryDate()), game, provider_factory, language="it",
    )
    assert [item.text for item in plan.actions] == ["Lia ha fatto la ronda."]
    assert limits == [STRUCTURED_OUTPUT_LIMIT, 2 * STRUCTURED_OUTPUT_LIMIT]
    assert game.options.num_predict == 1024


def test_offscreen_actions_can_be_turned_off_for_a_campaign(project, campaign):
    endpoint = routes(project)
    assert campaign.offscreen
    updated = endpoint["/api/campaigns/{campaign_id}/offscreen"](campaign.id, OffscreenSetting(enabled=False))
    assert not updated.offscreen and not project.campaign(campaign.id).offscreen


def test_time_route_advances_from_closed_scene_without_changing_the_transcript(project, make_scene):
    scene = make_scene([])
    closed, campaign = project.end_scene(scene.id, TimeAdvance(kind="giorni"))
    endpoint = routes(project)
    moved = endpoint["/api/sessions/{session_id}/time"](
        scene.id, TimeProgress(kind="giorni", since=campaign.date, expected_updated_at=closed.updated_at),
    )
    assert moved.session == project.read(scene.id) == closed
    assert project.campaign(campaign.id).date == StoryDate(day=3)


def test_campaign_time_is_available_before_any_scene(project, campaign, make_scene):
    advance = routes(project)["/api/campaigns/{campaign_id}/time"]
    moved = advance(campaign.id, CampaignTime(kind="giorni", since=campaign.date))
    assert moved.date == project.campaign(campaign.id).date == StoryDate(day=2)
    make_scene([])
    with pytest.raises(AppError) as error:
        advance(campaign.id, CampaignTime(kind="giorni"))
    assert error.value.status_code == 409


def test_offscreen_preview_can_be_retried_before_closing(project, campaign, make_scene):
    scene = make_scene(TURNS)
    provider = plan_provider([action("Lia", "Lia ha fatto la ronda.", day=2)])
    endpoint = routes(project, provider)
    propose = endpoint["/api/sessions/{session_id}/offscreen"]
    request = OffscreenRequest(since=campaign.date, advance=TimeAdvance(kind="giorni", days=2))
    valid_reply = provider.reply
    provider.reply = {"actions": [{"who": "Lia"}]}
    with pytest.raises(ProviderError):
        propose(scene.id, request)
    assert project.read(scene.id) == scene and project.campaign(campaign.id).date == campaign.date
    provider.reply = valid_reply
    plan = propose(scene.id, request)
    assert provider.requests[-1]["until"] == StoryDate(day=3).label()
    assert project.read(scene.id) == scene and read_scene_world(project, scene).events == []

    ended = endpoint["/api/sessions/{session_id}/end"](scene.id, EndSceneProgress(
        kind="giorni", days=2, since=campaign.date, expected_updated_at=scene.updated_at, actions=plan.actions,
    ))
    assert ended.session.closed and ended.campaign.date == StoryDate(day=3)
    assert read_scene_world(project, scene).events[-1].story_date == ended.campaign.date
    assert read_scene_archive(project, scene).entries[-1].story_date == ended.campaign.date


def test_failed_next_opening_allows_trying_end_scene_again(project, campaign, make_scene):
    scene = make_scene([])

    class Narrator:
        def __init__(self):
            self.openings = []

        def chat(self, messages):
            self.openings.append(messages)
            if len(self.openings) == 1:
                raise ProviderError("error.chatgpt.interrupted")
            return "*Lia osserva il ponte.*"

    provider = Narrator()
    end = routes(project, provider)["/api/sessions/{session_id}/end"]
    text = "Lia ha fatto la ronda."
    advance = EndSceneProgress(
        kind="giorni", since=campaign.date, expected_updated_at=scene.updated_at,
        actions=[OffscreenAction(**action("Lia", text))],
        next_scene=SceneSelection(campaign=campaign.id, location="valdombra", character="lia"),
    )
    with pytest.raises(ProviderError):
        end(scene.id, advance)
    assert project.read(scene.id) == scene and project.campaign(campaign.id).date == campaign.date
    assert read_scene_world(project, scene).events == [] and list_checkpoints(project, campaign) == []

    ended = end(scene.id, advance)
    assert ended.session.closed and ended.next_session.date == StoryDate(day=2)
    assert project.read(ended.next_session.id) == ended.next_session
    # The second opening; Lia then updates how she is now, from the memory of her action.
    assert text in provider.openings[1][0]["content"]
    assert read_scene_world(project, scene).events[-1].text == text
    autosave = list_checkpoints(project, ended.campaign)[-1]
    loaded = load_checkpoint(project, ended.campaign, autosave.id)
    open_scenes = [
        summary.id for summary in project.summaries()
        if summary.campaign == loaded.campaign.id and not summary.closed
    ]
    assert open_scenes == [loaded.session.id]


def test_the_narrator_played_gets_the_offscreen_actions_to_write_the_opening(project, campaign, make_scene):
    scene = make_scene([])
    advance = EndSceneProgress(
        kind="giorni", since=campaign.date, expected_updated_at=scene.updated_at,
        actions=[OffscreenAction(**action("Lia", "Lia ha fatto la ronda.", "Il ponte è chiuso."))],
        next_scene=SceneSelection(campaign=campaign.id, location="valdombra", character="lia", played=NARRATOR_SEAT),
    )

    ended = routes(project)["/api/sessions/{session_id}/end"](scene.id, advance)

    notes = ended.next_session.opening_notes
    assert ended.next_session.messages == [] and ended.campaign.played == NARRATOR_SEAT
    assert notes.actions == [OpeningAction(who="Lia", text="Lia ha fatto la ronda.", known_by="public", situation="Il ponte è chiuso.")]


def test_a_campaign_with_several_open_scenes_opens_no_other_until_they_close(project, campaign, make_scene):
    first = make_scene([])
    # Saved directly, as a campaign played before the one-open-scene rule would have it.
    arrived = project.campaign(campaign.id)
    arrived.date = arrived.date.advance(1, "mattina")
    selection = SceneSelection(campaign=campaign.id, location="valdombra", character="lia")
    second = project.prepare_scene(selection, arrived)
    project.save(second)
    project.save_campaign(arrived)
    endpoint = routes(project)

    with pytest.raises(SceneStillOpen):
        endpoint["/api/sessions/{session_id}/end"](first.id, EndSceneProgress(kind="giorni", next_scene=selection))
    assert project.read(first.id) == first and project.campaign(campaign.id) == arrived

    closed = endpoint["/api/sessions/{session_id}/end"](first.id, EndSceneProgress(kind="giorni")).session
    with pytest.raises(AppError) as error:
        endpoint["/api/sessions/{session_id}/time"](closed.id, TimeProgress(kind="giorni"))
    assert error.value.key == "error.time.scene_open"
    assert not project.read(second.id).closed


def test_failed_time_write_restores_campaign_scene_and_actions(project, campaign, make_scene, monkeypatch):
    scene = make_scene([])
    close_scene = Project.close_scene

    def fail_after_close(project, session):
        close_scene(project, session)
        raise OSError("could not finish saving")

    monkeypatch.setattr(Project, "close_scene", fail_after_close)
    advance = EndSceneProgress(kind="giorni", actions=[OffscreenAction(**action("Lia", "Lia ha chiuso il ponte."))])
    with pytest.raises(OSError):
        routes(project)["/api/sessions/{session_id}/end"](scene.id, advance)

    assert project.read(scene.id) == scene and project.campaign(campaign.id).date == campaign.date
    assert read_scene_world(project, scene).events == [] and read_scene_archive(project, scene).entries == []
    assert list_checkpoints(project, campaign) == []


def test_ending_a_scene_closes_the_questions_the_time_settled(project, campaign, make_scene):
    card = project.card_path(campaign.cards, "lia")
    card.write_text("---\npending:\n  - Rispondere al capitano\n---\n\n" + card.read_text(encoding="utf-8"), encoding="utf-8")
    scene = make_scene([])
    settled = Follow(question=1, outcome="failed", text="Rispondere al capitano", character="lia", card_list="pending")

    routes(project)["/api/sessions/{session_id}/end"](scene.id, EndSceneProgress(kind="giorni", days=7, settled=[settled]))

    assert project.card_data(campaign.cards, "lia").pending == []
    assert read_scene_archive(project, scene).card_history[-1].closed == ["Rispondere al capitano (fallito)"]


def test_ending_a_scene_leaves_the_off_screen_memories_to_the_next_profile_update(project, campaign, make_scene):
    scene = make_scene([])
    provider = plan_provider([])
    lia_acts = OffscreenAction(who="Lia", text="Lia ha fatto la ronda al ponte.", known_by="public",
                               situation="Lia è al ponte.", memory="Ho fatto la ronda al ponte.")

    routes(project, provider)["/api/sessions/{session_id}/end"](
        scene.id, EndSceneProgress(kind="giorni", days=2, actions=[lia_acts]),
    )

    assert provider.requests == []
    memory = read_scene_archive(project, scene).entries[-1]
    assert memory.origin == "offscreen" and [entry.id for entry in unread(read_scene_archive(project, scene))] == [memory.id]
