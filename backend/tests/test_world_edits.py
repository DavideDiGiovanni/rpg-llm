import json
from datetime import UTC, datetime

import pytest

import app.world.state as world
from app.core.models import ProjectDataError
from app.core.story_time import StoryDate
from app.i18n import AppError
from app.llm.provider import Settings
from app.training.collection import training_dir
from tests.test_world import WAREHOUSE


def routes(project, collecting=False):
    settings = Settings.read(project.settings_path).model_copy(update={"memory_data_collection": collecting})
    router = world.campaign_world_router(project, lambda: settings)
    return {
        f"{method} {route.path.removeprefix(router.prefix).lstrip('/')}": route.endpoint
        for route in router.routes for method in route.methods
    }


def date(day, season="primavera"):
    return StoryDate(season=season, day=day)


def event(identifier, text, day, origin="offscreen", status="approved", evidence=None):
    return world.WorldEvent(
        id=identifier, text=text, known_by="public", evidence=evidence, origin=origin, status=status,
        day=date(day).ordinal, story_date=date(day),
    )


def fact(identifier, subject, text, status="approved", kind="character"):
    return world.WorldFact(
        id=identifier, kind=kind, subject=subject, text=text, origin="model", status=status,
        created_at=datetime(2026, 12, 4, tzinfo=UTC),
    )


def page(project, campaign):
    return (project.campaign_dir(campaign.world, campaign.id) / world.WORLD_STATE_PAGE).read_text(encoding="utf-8")


def test_the_campaign_world_is_read_without_a_scene(project, campaign, make_scene):
    endpoints = routes(project)
    state = endpoints["GET "](campaign.id)
    assert state.events == [] and state.facts == [] and state.today == campaign.date

    scene = make_scene([WAREHOUSE])
    archive = world.read_world(project, campaign.cards)
    archive.analyzed[scene.id] = len(scene.messages) + 5
    world.save_world(project, campaign.cards, archive)
    with pytest.raises(ProjectDataError):
        world.read_scene_world(project, scene)
    assert endpoints["GET "](campaign.id).today == scene.date


def test_a_fact_by_hand_is_in_force_and_deleting_it_removes_every_version(project, campaign):
    world.save_world(project, campaign.cards, world.WorldArchive(facts=[
        fact("old", "Lia", "Lia custodisce la mappa nel magazzino."),
        fact("pending", "LIA", "Lia è partita per il nord.", status="pending"),
        fact("place", "Lia", "Una locanda chiamata come lei.", kind="location"),
    ]))
    endpoints = routes(project)
    state = endpoints["POST facts/manual"](
        campaign.id, world.ManualFact(kind="character", subject="Lia", text="Lia è tornata al ponte."),
    )
    assert [item.text for item in world.facts_in_force(world.read_world(project, campaign.cards))] == [
        "Lia è tornata al ponte.", "Una locanda chiamata come lei.",
    ]
    assert state.facts[-1].origin == "manual" and "Lia è tornata al ponte." in page(project, campaign)

    state = endpoints["DELETE facts"](campaign.id, "character", "lia")
    assert [item.id for item in state.facts] == ["place"]
    assert "Lia è tornata al ponte." not in page(project, campaign)
    with pytest.raises(AppError) as error:
        endpoints["DELETE facts"](campaign.id, "character", "Lia")
    assert error.value.status_code == 404


def test_an_event_by_hand_takes_its_place_by_date(project, campaign):
    world.save_world(project, campaign.cards, world.WorldArchive(events=[
        event("first", "Il ponte è crollato.", 2), event("later", "Il consiglio ha chiuso il mercato.", 9),
    ]))
    state = routes(project)["POST events/manual"](campaign.id, world.ManualEvent(
        text="Una nave è arrivata al porto.", known_by="present", story_date=date(5),
    ))
    assert [item.id for item in state.events][::2] == ["first", "later"]
    added = state.events[1]
    assert (added.origin, added.status, added.evidence, added.story_date) == ("manual", "approved", None, date(5))
    assert "Una nave è arrivata al porto." in page(project, campaign)


def test_an_approved_event_is_rewritten_and_redated(project, campaign):
    world.save_world(project, campaign.cards, world.WorldArchive(events=[
        event("first", "Il ponte è crollato.", 2), event("later", "Il consiglio ha chiuso il mercato.", 9),
    ]))
    endpoints = routes(project)
    state = endpoints["PATCH events/{event_id}"](campaign.id, "first", world.EventChange(
        text="Il ponte è crollato nella piena.", story_date=date(10), expected_text="Il ponte è crollato.",
    ))
    assert [item.id for item in state.events] == ["later", "first"]
    assert (state.events[1].text, state.events[1].proposed_text) == (
        "Il ponte è crollato nella piena.", "Il ponte è crollato.",
    )
    assert state.events[1].day == date(10).ordinal
    with pytest.raises(AppError) as error:
        endpoints["PATCH events/{event_id}"](campaign.id, "later", world.EventChange(
            text="Il mercato riapre domani.", expected_text="Un altro testo.",
        ))
    assert error.value.status_code == 409


def test_a_dismissed_event_is_not_edited_and_any_event_can_be_deleted(project, campaign):
    world.save_world(project, campaign.cards, world.WorldArchive(events=[
        event("gone", "Il ponte è crollato.", 2, status="dismissed"), event("kept", "Il mercato è chiuso.", 3),
    ]))
    endpoints = routes(project)
    with pytest.raises(AppError) as error:
        endpoints["PATCH events/{event_id}"](campaign.id, "gone", world.EventChange(text="Il ponte è in piedi."))
    assert error.value.status_code == 409
    state = endpoints["DELETE events/{event_id}"](campaign.id, "kept")
    assert [item.id for item in state.events] == ["gone"]
    assert "Il mercato è chiuso." not in page(project, campaign)


@pytest.mark.parametrize("collecting", [True, False])
def test_rewriting_an_approved_analysis_event_writes_its_review_again(project, campaign, collecting):
    evidence = world.WorldEvidence(session="scena", message_number=3, quote="Nel magazzino Lia riceve una mappa.")
    world.save_world(project, campaign.cards, world.WorldArchive(events=[
        event("scene", "Milo ha dato a Lia una mappa.", 2, origin="scene", evidence=evidence),
        event("hand", "Una nave è arrivata al porto.", 3, origin="manual"),
    ]))
    endpoints = routes(project, collecting)
    endpoints["PATCH events/{event_id}"](campaign.id, "scene", world.EventChange(text="Milo ha dato a Lia la mappa."))
    state = endpoints["PATCH events/{event_id}"](campaign.id, "hand", world.EventChange(text="Una nave è salpata."))
    assert state.events[1].proposed_text is None
    path = training_dir(project) / "reviews.jsonl"
    reviews = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    expected = [("scene", "scena", "approved", "Milo ha dato a Lia una mappa.", "Milo ha dato a Lia la mappa.")]
    assert [
        (review["id"], review["session"], review["decision"], review["model_text"], review["text"]) for review in reviews
    ] == (expected if collecting else [])
