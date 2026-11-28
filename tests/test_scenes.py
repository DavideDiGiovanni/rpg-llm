import pytest

from app.checkpoints import list_checkpoints, load_checkpoint
from app.i18n import AppError
from app.main import PlayerTurn, create_app
from app.provider import ProviderError
from app.storage import Campaign, CampaignRequest, SceneClosed, SceneSelection, StoryDate, StoryDateTaken, TimeAdvance, TimeSkip


def routes(project, provider=None):
    app = create_app(project.root, lambda _profile: provider)
    return {route.path: route.endpoint for route in app.routes if hasattr(route, "endpoint")}


def test_scene_starts_at_the_campaign_date(project, campaign):
    scene = project.create(SceneSelection(
        campaign=campaign.id, location="valdombra", character="lia", time_note="Sono passate tre settimane.",
    ))
    assert scene.date == StoryDate(day=1, moment="mattina")
    assert "# Momento della storia\nAnno 1, primavera, giorno 1, mattina. Prima di questa scena: Sono passate tre settimane." in (
        project.prompt(scene)
    )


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
    with pytest.raises(StoryDateTaken, match="Use “End scene”"):
        project.create(selection)
    project.pass_time(first.id, TimeSkip(kind="stesso_giorno", moment="pomeriggio"))
    with pytest.raises(StoryDateTaken, match="day 1, afternoon"):
        project.create(selection)
    project.end_scene(first.id, TimeAdvance(kind="stesso_giorno", moment="sera"))
    assert project.create(selection).date == StoryDate(day=1, moment="sera")


def test_same_day_must_move_forward(project, campaign, make_scene):
    scene = make_scene([])
    with pytest.raises(AppError):
        project.end_scene(scene.id, TimeAdvance(kind="stesso_giorno", moment="alba"))
    assert not project.read(scene.id).closed


def test_closed_scene_refuses_turns(project, make_scene):
    scene = make_scene([])
    endpoints = routes(project)
    ended = endpoints["/api/sessions/{session_id}/end"](scene.id, TimeAdvance(kind="giorni"))
    assert ended.session.closed
    with pytest.raises(AppError) as error:
        endpoints["/api/sessions/{session_id}/turn"](scene.id, PlayerTurn(content="Saluto Lia."))
    assert error.value.status_code == 409
    with pytest.raises(AppError) as error:
        endpoints["/api/sessions/{session_id}/end"](scene.id, TimeAdvance(kind="giorni"))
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
    moved = endpoints["/api/sessions/{session_id}/time"](scene.id, TimeSkip(kind="giorni", days=30))
    assert moved.session.date == StoryDate(year=2)
    assert moved.session.weather == moved.campaign.weather(moved.session.date)
    assert moved.session.weather.label() in project.prompt(moved.session)
    assert moved.session.date_at(1) == day
    assert moved.session.date_at(2) == moved.session.date
