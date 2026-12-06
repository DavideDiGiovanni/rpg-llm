import pytest

from app.core.models import Message, SceneSelection, TimeAdvance
from app.core.story_time import StoryDate
from app.llm.provider import Settings
from app.memories.archive import read_scene_archive
from app.world.offscreen import OffscreenRequest, apply_offscreen, propose_offscreen
from app.world.offscreen_cast import action_limit, time_scale
from app.world.state import WorldArchive, WorldEvent, read_scene_world, save_world
from tests.conftest import JsonProvider


pytestmark = pytest.mark.usefixtures("italian")
TURNS = [("Ciao.", "*Lia annuisce.*")]


def day(number):
    return StoryDate().advance(number - 1, "mattina")


def write_card(project, campaign, slug, front_matter, body):
    path = project.card_path(campaign.cards, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{front_matter}---\n\n{body}\n", encoding="utf-8")


def propose(project, scene, since, reply, note=""):
    provider = JsonProvider(reply)
    game = Settings.read(project.settings_path).game
    plan = propose_offscreen(
        project, project.read(scene.id), OffscreenRequest(since=since, note=note), game, lambda _profile: provider,
        language="it",
    )
    return plan, provider


def questions(request, name):
    character = next(character for character in request["characters"] if character["name"] == name)
    return {item["kind"]: (item["number"], item["text"]) for item in character["open"]}


@pytest.mark.parametrize(("days", "scale", "limit"), [(0, "micro", 2), (1, "micro", 3), (7, "medium", 5), (30, "macro", 8)])
def test_the_time_passed_sets_the_scale_and_the_number_of_actions(days, scale, limit):
    since = StoryDate()
    until = since.advance(days, "sera")
    assert (time_scale(since, until), action_limit(since, until, "")) == (scale, limit)
    assert action_limit(since, until, "Una rivolta.") == 8


def test_the_scales_add_up_the_questions_of_the_card(project, campaign, make_scene):
    write_card(project, campaign, "lia", (
        "pending:\n  - Rispondere al capitano\ngoals:\n  - Diventare sergente\nambition: Comandare la guardia\n"
    ), "# Lia\n\nLia è una guardia di Valdombra.")
    scene = make_scene(TURNS)
    since = project.campaign(campaign.id).date
    project.end_scene(scene.id, TimeAdvance(kind="giorni"))
    kinds = {}
    for days in (1, 7, 30):
        arrived = project.campaign(campaign.id)
        arrived.date = since.advance(days, "mattina")
        project.save_campaign(arrived)
        _plan, provider = propose(project, scene, since, {"actions": [], "settled": []})
        kinds[days] = set(questions(provider.requests[0], "Lia"))
    assert kinds == {1: {"pending"}, 7: {"pending", "goal"}, 30: {"pending", "goal", "ambition"}}


def test_whoever_a_recent_event_touches_may_act_even_if_never_met(project, campaign, make_scene):
    write_card(project, campaign, "berto", "relations:\n  - character: lia\n    bond: padre\n", "# Berto\n\nIl padre di Lia.")
    write_card(project, campaign, "milo", "", "# Milo\n\nUn mugnaio che nessuno ha nominato.")
    write_card(project, campaign, "elowen", "", "# Elowen\n\nUna guaritrice.")
    write_card(project, campaign, "lia", "goals:\n  - Chiedere a Elowen di curarle il braccio\n", "# Lia\n\nUna guardia.")
    scene = make_scene([])
    save_world(project, campaign.cards, WorldArchive(events=[WorldEvent(
        id="ferita", text="Lia è stata ferita al ponte.", known_by="public", evidence=None, status="approved",
        story_date=scene.date, place="valdombra",
    )]))
    since = scene.date
    project.end_scene(scene.id, TimeAdvance(kind="giorni", days=3))

    _plan, provider = propose(project, scene, since, {"actions": [], "settled": []})

    request = provider.requests[0]
    # Lia, named in the event; Berto, her father; Elowen, named in her goal; the Viandante, played. Not Milo.
    assert {character["name"] for character in request["characters"]} == {"Lia", "Berto", "Elowen", "Viandante"}
    assert questions(request, "Berto")["event"][1] == "Lia è stata ferita al ponte."
    assert request["characters"][0]["name"] == "Lia"
    assert next(item for item in request["characters"] if item["name"] == "Berto")["relations"]


def test_an_action_follows_open_questions_and_closes_what_the_time_settled(project, campaign, make_scene):
    write_card(project, campaign, "lia", (
        "pending:\n  - Domani parlare con il Viandante alla locanda\n"
        "goals:\n  - Portare i sacchi di farina al mulino\n"
    ), "# Lia\n\nUna guardia di Valdombra.")
    scene = make_scene(TURNS)
    since = project.campaign(campaign.id).date
    project.end_scene(scene.id, TimeAdvance(kind="giorni", days=14))
    reply = {"actions": [
        {"who": "Lia", "text": "Lia ha portato i sacchi di farina al mulino.", "known_by": "public", "situation": "",
         "memory": "Ho portato la farina al mulino.", "intensity": "light", "reveals": None, "told_to": [],
         "follows": [{"question": 3, "outcome": "done"}], "participants": [
             {"who": "Viandante", "memory": "Ho aiutato Lia con i sacchi.", "intensity": "light"},
             {"who": "Lia", "memory": "Doppione.", "intensity": "light"},
         ], "place": "valdombra", "day": 4},
        {"who": "Lia", "text": "Lia ha fatto la ronda senza motivo.", "known_by": "public", "situation": "",
         "memory": "", "intensity": None, "reveals": None, "told_to": [], "follows": [{"question": 99, "outcome": "done"}],
         "participants": [], "place": "altrove", "day": 0},
    ], "settled": [{"question": 2, "outcome": "done"}, {"question": 1, "outcome": "done"}]}

    plan, provider = propose(project, scene, since, reply)

    request = provider.requests[0]
    assert request["scale"] == "macro" and request["scene_endings"][0]["number"] == 1
    assert questions(request, "Lia") == {
        "pending": (2, "Domani parlare con il Viandante alla locanda"), "goal": (3, "Portare i sacchi di farina al mulino"),
    }
    # The action of no open question is dropped; the scene is no card's item to settle.
    action, = plan.actions
    assert [(follow.card_list, follow.character, follow.outcome) for follow in action.follows] == [("goals", "lia", "done")]
    assert [person.who for person in action.participants] == ["Viandante"]
    assert action.when == since.advance(4, project.campaign(campaign.id).date.moment)
    assert [(follow.card_list, follow.text) for follow in plan.settled] == [
        ("pending", "Domani parlare con il Viandante alla locanda"),
    ]

    result = apply_offscreen(project, project.read(scene.id), plan, language="it")

    assert (result.events, result.memories, result.closed) == (1, 2, 2)
    data = project.card_data(campaign.cards, "lia")
    assert (data.pending, data.goals) == ([], [])
    history = read_scene_archive(project, scene, "lia").card_history[-1]
    assert history.closed == [
        "Portare i sacchi di farina al mulino (riuscito)", "Domani parlare con il Viandante alla locanda (riuscito)",
    ]
    event = read_scene_world(project, scene).events[-1]
    assert (event.witnesses, event.place, event.story_date) == (["lia", "viandante"], "valdombra", action.when)
    helper = read_scene_archive(project, scene, "viandante").entries[-1]
    assert (helper.text, helper.voice, helper.story_date) == ("Ho aiutato Lia con i sacchi.", "first", action.when)


def test_the_time_passing_starts_from_every_scene_of_the_same_moment(project, campaign):
    write_card(project, campaign, "berto", "", "# Berto\n\nL'oste.")
    scenes = []
    for character, line in (("berto", "*Berto asciuga i boccali.*"), ("lia", "*Lia fa la ronda.*")):
        scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character=character))
        scene.messages += [Message(role="user", content="Ciao."), Message(role="assistant", content=line)]
        project.save(scene)
        scenes.append(scene)
        if character == "berto":
            project.close_scene(scene)
    since = scenes[-1].date
    project.end_scene(scenes[-1].id, TimeAdvance(kind="giorni"))

    _plan, provider = propose(project, scenes[-1], since, {"actions": [], "settled": []})

    request = provider.requests[0]
    endings = request["scene_endings"]
    assert [(ending["number"], ending["messages"][-1]["content"]) for ending in endings] == [
        (1, "*Berto asciuga i boccali.*"), (2, "*Lia fa la ronda.*"),
    ]
    # Berto, of the scene closed earlier at the same moment, is among those present.
    assert {"Berto", "Lia"} <= {character["name"] for character in request["characters"]}
