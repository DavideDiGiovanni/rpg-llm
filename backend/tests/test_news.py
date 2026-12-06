import json

import pytest

from app.core.models import TimeAdvance
from app.core.story_time import StoryDate
from app.llm.provider import ChatResult, Settings
from app.scenes.turns import character_turn
from app.world.news import CampaignNews, knowledge
from app.world.offscreen import OffscreenRequest, apply_offscreen, propose_offscreen
from app.world.state import WorldArchive, WorldEvent, read_world, save_world, world_router
from tests.conftest import NO_REPETITIONS, JsonProvider


pytestmark = pytest.mark.usefixtures("italian")
HOMES = {"rowena": "borgo/locanda", "brom": "borgo/fucina", "elowen": "colline/capanna", "tobren": "borgo/locanda"}


def day(number):
    return StoryDate().advance(number - 1, "mattina")


def event(identifier, known_by, *, on=1, place="borgo/locanda", witnesses=(), reveals=None, teller=None):
    return WorldEvent(
        id=identifier, text=f"Accade {identifier}.", known_by=known_by, evidence=None, status="approved",
        story_date=day(on), place=place, witnesses=list(witnesses), reveals=reveals, teller=teller,
    )


def known(events, today):
    return {event_id: {who: knowing.how for who, knowing in knowers.items()}
            for event_id, knowers in knowledge(events, HOMES, day(today)).items()}


def test_a_public_event_reaches_whoever_lives_around_it_from_the_next_day():
    brawl = [event("rissa", "public", witnesses=["rowena"])]
    assert known(brawl, 1)["rissa"] == {"rowena": "seen"}
    assert known(brawl, 2)["rissa"] == {"rowena": "seen", "brom": "heard", "tobren": "heard"}


def test_a_loud_event_reaches_the_whole_region_after_a_few_days_and_a_secret_only_its_witnesses():
    events = [event("drago", "loud", place="colline/mulino"), event("grano", "secret", witnesses=["tobren"])]
    assert known(events, 2)["drago"] == {"elowen": "heard"}
    assert known(events, 4)["drago"] == {"elowen": "heard"}
    assert set(known([event("drago", "loud", place="borgo")], 4)["drago"]) == {"rowena", "brom", "tobren"}
    assert known(events, 30)["grano"] == {"tobren": "seen"}


def test_a_told_secret_passes_to_whoever_heard_it_and_a_public_telling_spreads_it():
    events = [
        event("grano", "secret", witnesses=["tobren"]),
        event("confidenza", "present", on=2, witnesses=["tobren", "rowena"], reveals="grano", teller="tobren"),
        event("osteria", "public", on=3, witnesses=["rowena"], reveals="confidenza", teller="rowena"),
    ]
    knowers = knowledge(events, HOMES, day(5))
    assert knowers["grano"]["rowena"].how == "told" and knowers["grano"]["rowena"].source == "tobren"
    # Brom heard at the inn how Rowena learned it, and so heard of the grain too, as a rumor.
    assert knowers["grano"]["brom"].how == "heard" and knowers["confidenza"]["brom"].how == "heard"
    assert "elowen" not in knowers["grano"]


def world_routes(project, provider):
    settings = Settings.read(project.settings_path)
    router = world_router(project, lambda: settings, lambda _profile: provider)
    return {f"{next(iter(route.methods))} {route.path.split('/world', 1)[1]}": route.endpoint for route in router.routes}


class WorldProvider:
    def __init__(self, reply):
        self.reply, self.requests = reply, []

    def structured_chat(self, messages, schema):
        sources = json.loads(messages[1]["content"])
        if "first_new" in sources:
            return ChatResult(content=json.dumps(NO_REPETITIONS), done_reason="stop")
        self.requests.append(sources)
        return ChatResult(content=json.dumps(self.reply), done_reason="stop")


def test_the_analysis_records_witnesses_what_is_told_and_what_shows_from_afar(project, campaign, make_scene):
    save_world(project, campaign.cards, WorldArchive(events=[event("grano", "secret", place=None, witnesses=["lia"])]))
    scene = make_scene([("Ascolto.", "*Lia sussurra al Viandante chi nasconde il grano; un lampo illumina il ponte.*")])
    provider = WorldProvider({"events": [{
        "message_number": 3, "quote": "Lia sussurra al Viandante chi nasconde il grano",
        "text": "Lia ha confidato al Viandante chi nasconde il grano", "known_by": "present",
        "afar": "Un lampo ha illuminato il ponte.", "reveals": 1, "teller": "Lia", "told_to": ["Viandante"],
    }], "characters": [], "locations": []})

    state = world_routes(project, provider)["POST /analyze"](scene.id)

    assert provider.requests[0]["known_events"] == [{"number": 1, "text": "Accade grano.", "known_by": "secret"}]
    told, afar = state.events[1:]
    assert (told.witnesses, told.reveals, told.teller, told.place) == (["lia", "viandante"], "grano", "lia", "valdombra")
    assert (afar.text, afar.known_by, afar.place, afar.witnesses) == ("Un lampo ha illuminato il ponte.", "public", "valdombra", [])


def test_off_screen_a_character_tells_a_secret_it_knows(project, campaign, make_scene):
    save_world(project, campaign.cards, WorldArchive(events=[event("grano", "secret", place=None, witnesses=["lia"])]))
    scene = make_scene([])
    project.end_scene(scene.id, TimeAdvance(kind="giorni"))
    provider = JsonProvider({"actions": [{
        "who": "Lia", "text": "Lia ha raccontato al Viandante del grano nascosto.", "known_by": "present",
        "situation": "", "memory": "Ho raccontato al Viandante del grano.", "intensity": "light",
        "reveals": 1, "told_to": ["Viandante"], "follows": [{"question": 1, "outcome": "advanced"}],
    }]})
    game = Settings.read(project.settings_path).game

    plan = propose_offscreen(
        project, project.read(scene.id), OffscreenRequest(since=StoryDate()), game, lambda _profile: provider,
        language="it",
    )
    request = provider.requests[0]
    assert request["known_secrets"] == [{"number": 1, "text": "Accade grano."}]
    assert [character.get("knows_secrets") for character in request["characters"]] == [[1], None]
    assert "revealed" not in provider.schemas[0]["$defs"]["OffscreenAction"]["properties"]
    assert plan.actions[0].revealed == "grano"

    apply_offscreen(project, project.read(scene.id), plan, language="it")
    news = CampaignNews(project, campaign.cards, project.campaign(campaign.id).date)
    assert news.knowers("grano")["viandante"].how == "told"
    assert news.knowers("grano")["viandante"].source == "lia"
    assert read_world(project, campaign.cards).events[-1].witnesses == ["lia", "viandante"]


def test_a_character_hears_the_news_of_its_town_in_its_turn(project, campaign, make_scene):
    card = project.card_path(campaign.cards, "lia")
    card.write_text("---\nhome: valdombra\n---\n" + card.read_text(encoding="utf-8"), encoding="utf-8")
    save_world(project, campaign.cards, WorldArchive(events=[event("ponte", "public", place="valdombra")]))
    scene = make_scene([])
    scene = scene.model_copy(update={"date": day(3)})

    turn = character_turn(project, scene, "lia", "", "it")

    assert "(si dice, 2 giorni fa) Accade ponte." in turn
    assert "Accade ponte." not in character_turn(project, scene, "viandante", "", "it")


def test_the_rumors_of_a_location_are_talked_about_until_fresher_news(project, campaign):
    path = project.location_dir(campaign.cards) / "valdombra" / "card.md"
    path.write_text("---\nrumors:\n- Di notte si vede una luce al mulino.\n---\n" + path.read_text(encoding="utf-8"),
                    encoding="utf-8")
    assert not project.location_card(campaign.cards, "valdombra").startswith("---")

    talk = CampaignNews(project, campaign.cards, day(2)).talk_of("valdombra")
    assert [event.text for event in talk] == ["Di notte si vede una luce al mulino."]

    save_world(project, campaign.cards, WorldArchive(events=[
        event("rissa", "public", on=20, place="valdombra"), event("incendio", "loud", on=18, place="valdombra"),
    ]))
    talk = CampaignNews(project, campaign.cards, day(21)).talk_of("valdombra")
    assert [event.id for event in talk] == ["incendio", "rissa"]


def test_the_campaign_window_shows_who_knows_each_event_and_changes_its_reach(project, campaign):
    from app.main import create_app
    from app.world.state import EventChange
    from tests.conftest import all_routes

    save_world(project, campaign.cards, WorldArchive(events=[event("grano", "secret", place=None, witnesses=["lia"])]))
    endpoints = {route.path: route.endpoint for route in all_routes(create_app(project.root, None)) if hasattr(route, "endpoint")}
    knowers = endpoints["/api/campaigns/{campaign_id}/world/knowers"](campaign.id)
    assert [(knower.name, knower.how) for knower in knowers["grano"]] == [("Lia", "seen")]

    patch = next(route.endpoint for route in all_routes(create_app(project.root, None))
                 if getattr(route, "path", "") == "/api/campaigns/{campaign_id}/world/events/{event_id}" and "PATCH" in route.methods)
    patch(campaign.id, "grano", EventChange(text="Accade grano.", known_by="public", witnesses=["lia", "viandante"]))
    changed = read_world(project, campaign.cards).events[0]
    assert (changed.known_by, changed.witnesses) == ("public", ["lia", "viandante"])


def test_the_rumors_of_the_world_are_old_talk_not_news(project, campaign, make_scene):
    card = project.card_path(campaign.cards, "lia")
    card.write_text("---\nhome: valdombra\n---\n" + card.read_text(encoding="utf-8"), encoding="utf-8")
    path = project.location_dir(campaign.cards) / "valdombra" / "card.md"
    path.write_text("---\nrumors:\n- Il Viandante ruba ai mercanti.\n---\n" + path.read_text(encoding="utf-8"),
                    encoding="utf-8")
    scene = make_scene([("Saluto.", "*Il Viandante si avvicina.*")])

    news = CampaignNews(project, campaign.cards, day(2))
    assert news.news("lia", "it") == []
    assert news.heard_about("lia", lambda text: "Viandante" in text, "it") == ["(si dice) Il Viandante ruba ai mercanti."]
    assert "(si dice) Il Viandante ruba ai mercanti." in character_turn(project, scene, "lia", "", "it")
