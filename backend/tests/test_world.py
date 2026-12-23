import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

import app.world.state as world
from app.core.models import Message, SceneSelection
from app.core.schemas import ProposalReview
from app.i18n import AppError
from app.llm.memory_log import memory_log_path
from app.llm.provider import ChatResult, Settings
from app.llm.structured import STRUCTURED_OUTPUT_LIMIT
from app.llm.tokens import estimate_tokens
from tests.conftest import NO_REPETITIONS


WAREHOUSE = ("Le mostro la mappa nel magazzino.", "*Nel magazzino Lia riceve una mappa.* «La custodirò!» *promette Lia.*")
BRIDGE = ("Torno al ponte.", "*Al ponte il consiglio ha raddoppiato le guardie.*")
FILLER = " Le lanterne del ponte oscillano nel vento della sera." * 120


class WorldProvider:
    def __init__(self, reply, unify=NO_REPETITIONS):
        self.reply = reply
        self.unify = unify
        self.batches = []

    def structured_chat(self, messages, schema):
        sources = json.loads(messages[1]["content"])
        if "first_new" in sources:
            return ChatResult(content=json.dumps(self.unify), done_reason="stop")
        self.batches.append(sources["new_messages"][0]["message_number"])
        return ChatResult(content=json.dumps(self.reply(sources)), done_reason="stop")


def analysis(events=(), characters=(), locations=()):
    return {"events": list(events), "characters": list(characters), "locations": list(locations)}


def routes(project, provider, num_ctx=None):
    settings = Settings.read(project.settings_path)
    if num_ctx is not None:
        options = settings.memory.options.model_copy(update={"num_ctx": num_ctx})
        settings = settings.model_copy(update={"memory": settings.memory.model_copy(update={"options": options})})
    router = world.world_router(project, lambda: settings, lambda _profile: provider)
    return {f"{next(iter(route.methods))} {route.path.split('/world', 1)[1]}": route.endpoint for route in router.routes}


def test_quote_with_a_wrong_number_is_found_in_another_narrator_message(project, make_scene):
    scene = make_scene([("Saluto.", "*Il ponte è deserto.*"), WAREHOUSE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis(events=[
        {"text": "Milo ha consegnato a Lia una mappa", "known_by": "secret", "message_number": 3,
         "quote": "Nel magazzino Lia riceve una mappa."},
    ])))
    state = endpoints["POST /analyze"](scene.id)
    assert [event.evidence.message_number for event in state.events] == [5]


def test_proposals_are_checked_against_the_transcript(project, make_scene):
    scene = make_scene([WAREHOUSE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis(
        events=[
            {"text": "Milo ha consegnato a Lia una mappa in segreto", "known_by": "secret", "message_number": 3,
             "quote": "Nel magazzino Lia riceve una mappa."},
            {"text": "Lia ha presentato la mappa in consiglio", "known_by": "public", "message_number": 3,
             "quote": "Lia corre dal consiglio."},
        ],
        characters=[{"name": "Lia", "text": "Lia è nel magazzino e custodisce una mappa.", "message_number": 3,
                     "quote": "«La custodirò!» promette Lia."}],
    )))
    state = endpoints["POST /analyze"](scene.id)
    assert [event.text for event in state.events] == ["Milo ha consegnato a Lia una mappa in segreto"]
    assert state.events[0].evidence.quote == "Nel magazzino Lia riceve una mappa"
    assert state.events[0].day == 1
    assert [fact.subject for fact in state.facts] == ["Lia"]
    assert state.analyzed_messages == 3 and state.rejected_proposals == 1
    record = json.loads(memory_log_path(project).read_text().splitlines()[-1])
    assert record["task"] == "world" and record["proposals"][1]["outcome"] == "rejected"


@pytest.mark.parametrize("repair_succeeds", [True, False])
def test_world_retries_an_overlong_fact_once(project, make_scene, repair_succeeds):
    scene = make_scene([WAREHOUSE])
    short_text = "Lia è nel magazzino e custodisce una mappa."
    long_text = short_text + " E conserva anche altri oggetti." * 27
    valid_fact = {"name": "Milo", "text": "Milo era presente nel magazzino.", "message_number": 3,
                  "quote": "Nel magazzino Lia riceve una mappa."}
    long_fact = {"name": "Lia", "text": long_text, "message_number": 3,
                 "quote": "«La custodirò!» promette Lia."}
    original = analysis(characters=[valid_fact, long_fact])
    calls = []

    class Provider:
        def structured_chat(self, messages, schema):
            calls.append(messages)
            if len(calls) == 1:
                return ChatResult(content=json.dumps(original), done_reason="stop")
            return ChatResult(content=json.dumps(analysis(characters=[
                valid_fact, {**long_fact, "text": short_text if repair_succeeds else long_text},
            ])), done_reason="stop")

    endpoints = routes(project, Provider())
    if repair_succeeds:
        state = endpoints["POST /analyze"](scene.id)
        assert state.analyzed_messages == 3
        assert {fact.subject: fact.text for fact in state.facts} == {"Milo": valid_fact["text"], "Lia": short_text}
    else:
        with pytest.raises(AppError) as error:
            endpoints["POST /analyze"](scene.id)
        assert error.value.key == "error.memory_profile.unreadable"
        assert endpoints["GET "](scene.id).analyzed_messages == 0

    assert len(calls) == 2
    assert calls[1][:2] == calls[0]
    assert json.loads(calls[1][2]["content"]) == original
    assert "characters.1.text: at most 800 characters" in calls[1][3]["content"]
    first_record = json.loads(memory_log_path(project).read_text().splitlines()[0])
    assert first_record["validation_errors"] == [
        {"field": ["characters", 1, "text"], "message": "String should have at most 800 characters"},
    ]


def test_shortening_a_fact_keeps_the_retry_of_truncated_replies(project, make_scene):
    scene = make_scene([WAREHOUSE])
    fact = {"name": "Lia", "text": "Lia custodisce una mappa.", "message_number": 3,
            "quote": "«La custodirò!» promette Lia."}
    truncated = ChatResult(content="", done_reason="length")
    replies = [
        truncated,
        ChatResult(content=json.dumps(analysis(characters=[{**fact, "text": "Mappa. " * 120}])), done_reason="stop"),
        truncated,
        ChatResult(content=json.dumps(analysis(characters=[fact])), done_reason="stop"),
    ]
    limits = []

    class Provider:
        def __init__(self, profile):
            self.limit = profile.options.num_predict

        def structured_chat(self, messages, schema):
            limits.append(self.limit)
            return replies[len(limits) - 1]

    settings = Settings.read(project.settings_path)
    router = world.world_router(project, lambda: settings, Provider)
    analyze = next(route.endpoint for route in router.routes if route.path.endswith("/world/analyze"))

    assert analyze(scene.id).analyzed_messages == 3
    first, doubled = limits[:2]
    assert limits == [first, doubled, first, doubled] and doubled > first


def test_approved_state_reaches_markdown_and_context(project, make_scene):
    scene = make_scene([WAREHOUSE, BRIDGE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis(
        events=[{"text": "Milo ha consegnato a Lia una mappa in segreto", "known_by": "secret", "message_number": 3,
                 "quote": "Nel magazzino Lia riceve"}],
        locations=[{"name": "Valdombra", "text": "Il consiglio ha raddoppiato le guardie al ponte.",
                    "message_number": 5, "quote": "il consiglio ha raddoppiato le guardie"}],
    )))
    state = endpoints["POST /analyze"](scene.id)
    endpoints["PUT /events/{event_id}"](scene.id, state.events[0].id, ProposalReview(status="approved"))
    endpoints["PUT /facts/{fact_id}"](scene.id, state.facts[0].id, ProposalReview(status="approved"))
    markdown = (world.campaign_dir(project, scene) / "world_state.md").read_text()
    # The page on disk is in the interface language.
    assert "## Locations\n\n### Valdombra\n\nIl consiglio ha raddoppiato le guardie al ponte." in markdown
    assert "- Year 1, spring, day 1: Milo ha consegnato a Lia una mappa in segreto (secret)" in markdown
    context = world.world_context(project, scene, 1024, "it")
    assert "# Stato del mondo" in context and "(segreto)" in context


@pytest.mark.parametrize("kind, edit_body", [("event", world.WorldEventEdit), ("fact", world.WorldFactEdit)])
def test_edit_pending_world_proposal_before_approval(project, make_scene, kind, edit_body):
    scene = make_scene([WAREHOUSE, BRIDGE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis(
        events=[{"text": "Milo ha consegnato a Lia una mappa in segreto", "known_by": "secret", "message_number": 3,
                 "quote": "Nel magazzino Lia riceve"}],
        locations=[{"name": "Valdombra", "text": "Il consiglio ha raddoppiato le guardie al ponte.",
                    "message_number": 5, "quote": "il consiglio ha raddoppiato le guardie"}],
    )))
    collection_name = f"{kind}s"
    path = f"/{collection_name}/{{{kind}_id}}"
    original = getattr(endpoints["POST /analyze"](scene.id), collection_name)[0]
    edit = endpoints[f"PATCH {path}"]
    review = endpoints[f"PUT {path}"]
    final_text = "Testo definitivo della proposta."

    edit(scene.id, original.id, edit_body(text="Prima correzione della proposta."))
    state = edit(scene.id, original.id, edit_body(text=f"  {final_text}  "))
    edited = original.model_copy(update={"text": final_text, "proposed_text": original.text})
    assert getattr(state, collection_name) == [edited]
    assert getattr(world.read_scene_world(project, scene), collection_name) == [edited]
    assert final_text not in endpoints["GET /markdown"](scene.id).markdown

    for status in ("approved", "dismissed"):
        with pytest.raises(AppError) as changed:
            review(scene.id, original.id, world.WorldReview(status=status, expected_text=original.text))
        assert (changed.value.key, changed.value.status_code) == ("error.proposal.changed", 409)
    with pytest.raises(AppError) as changed:
        edit(scene.id, original.id, edit_body(text=original.text, expected_text=original.text))
    assert (changed.value.key, changed.value.status_code) == ("error.proposal.changed", 409)
    assert getattr(world.read_scene_world(project, scene), collection_name) == [edited]

    state = review(scene.id, original.id, world.WorldReview(status="approved", expected_text=final_text))
    assert getattr(state, collection_name) == [edited.model_copy(update={"status": "approved"})]
    markdown = (world.campaign_dir(project, scene) / "world_state.md").read_text()
    assert final_text in markdown and original.text not in markdown
    assert final_text in world.world_context(project, scene, 1024, "it")

    for status in ("approved", "dismissed"):
        review(scene.id, original.id, ProposalReview(status=status))
        with pytest.raises(AppError) as closed:
            edit(scene.id, original.id, edit_body(text="Altra correzione della proposta."))
        assert (closed.value.key, closed.value.status_code) == ("error.proposal.not_pending", 409)
        saved = getattr(world.read_scene_world(project, scene), collection_name)[0]
        assert (saved.text, saved.status) == (final_text, status)


@pytest.mark.parametrize("edit_body, limit", [(world.WorldEventEdit, 500), (world.WorldFactEdit, 800)])
def test_world_proposal_edit_text_limits(edit_body, limit):
    assert edit_body(text="a" * 8).text == "a" * 8
    assert edit_body(text="a" * limit).text == "a" * limit
    for text in ("  1234567  ", "a" * (limit + 1)):
        with pytest.raises(ValidationError):
            edit_body(text=text)


def event(identifier, text, status="pending"):
    return world.WorldEvent(
        id=identifier, text=text, known_by="public", evidence=None, origin="offscreen", status=status,
    )


def fact(identifier, subject, text):
    return world.WorldFact(
        id=identifier, kind="character", subject=subject, text=text, origin="manual", status="approved",
        created_at=datetime(2026, 11, 28, tzinfo=UTC),
    )


def test_approving_an_event_keeps_its_place(project, make_scene):
    scene = make_scene([WAREHOUSE])
    world.save_world(project, scene.cards, world.WorldArchive(events=[event("e1", "Prima"), event("e2", "Poi")]))
    endpoints = routes(project, WorldProvider(lambda sources: analysis()))
    endpoints["PUT /events/{event_id}"](scene.id, "e2", ProposalReview(status="approved"))
    state = endpoints["PUT /events/{event_id}"](scene.id, "e1", ProposalReview(status="approved"))
    assert [item.id for item in state.events] == ["e1", "e2"]


def test_context_prefers_the_facts_about_the_scene(project, make_scene):
    scene = make_scene([WAREHOUSE])
    distant = [fact(f"f{index}", f"Persona{index} Lontana", "Vive lontano dal ponte e non scrive da mesi. " * 6)
               for index in range(8)]
    world.save_world(project, scene.cards, world.WorldArchive(
        facts=[*distant, fact("lia", "Lia", "Lia custodisce la mappa.")],
        events=[event("e1", "Il consiglio ha chiuso il mercato", "approved")],
    ))
    context = world.world_context(project, scene, 200, "it")
    assert "Lia custodisce la mappa." in context
    assert "Il consiglio ha chiuso il mercato" in context
    assert "Persona7 Lontana" not in context


@pytest.mark.parametrize("characters", [[], ["lia", "berto"]])
def test_world_context_includes_the_location_and_all_cast_members(project, campaign, characters):
    project.create_cast_card(campaign.cards, "# Berto\n\nIl custode del ponte.")
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=characters))
    place = fact("place", "Valdombra", "Il ponte è interrotto.").model_copy(update={"kind": "location"})
    distant = [fact(f"f{index}", f"Persona{index}", "Vive lontano dal ponte. " * 18) for index in range(10)]
    world.save_world(project, scene.cards, world.WorldArchive(facts=[
        *distant, place, fact("lia", "Lia", "Lia custodisce la mappa."), fact("berto", "Berto", "Berto ha la chiave."),
    ]))
    context = world.world_context(project, scene, 135, "it")
    assert "Il ponte è interrotto." in context
    if characters:
        assert "Lia custodisce la mappa." in context and "Berto ha la chiave." in context
        assert "Persona0" not in context


def test_world_context_follows_with_the_locations_containing_the_scene(project, campaign):
    castle = project.location_dir(campaign.cards) / "valcrest" / "castello"
    castle.mkdir(parents=True)
    (castle / "opening.md").write_text("*Le torri.*", encoding="utf-8")
    scene = project.create(SceneSelection(campaign=campaign.id, location="valcrest/castello"))
    city = fact("city", "Valcrest", "Le porte sono chiuse.").model_copy(update={"kind": "location"})
    distant = [fact(f"f{index}", f"Persona{index}", "Vive lontano dal ponte. " * 18) for index in range(10)]
    world.save_world(project, scene.cards, world.WorldArchive(facts=[*distant, city]))
    context = world.world_context(project, scene, 135, "it")
    assert "Le porte sono chiuse." in context
    assert "Persona0" not in context


def test_manual_fact_and_undo(project, make_scene):
    scene = make_scene([WAREHOUSE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis()))
    first = world.ManualFact(kind="character", subject="Lia", text="Lia è di guardia al ponte.")
    second = world.ManualFact(kind="character", subject="lia", text="Lia è a casa, in via del Forno.")
    endpoints["POST /facts/manual"](scene.id, first)
    state = endpoints["POST /facts/manual"](scene.id, second)
    assert [fact.text for fact in world.facts_in_force(world.read_scene_world(project, scene))] == [second.text]
    endpoints["PUT /facts/{fact_id}"](scene.id, state.facts[-1].id, ProposalReview(status="pending"))
    assert [fact.text for fact in world.facts_in_force(world.read_scene_world(project, scene))] == [first.text]


def test_scene_that_fits_the_context_is_analyzed_at_once(project, make_scene):
    scene = make_scene([(WAREHOUSE[0] + FILLER, WAREHOUSE[1] + FILLER), (BRIDGE[0] + FILLER, BRIDGE[1] + FILLER)])
    provider = WorldProvider(lambda sources: analysis())
    assert routes(project, provider)["POST /analyze"](scene.id).analyzed_messages == 5
    assert provider.batches == [1]


def test_long_scene_is_saved_batch_by_batch(project, make_scene):
    turns = [WAREHOUSE, BRIDGE, WAREHOUSE, BRIDGE]
    scene = make_scene([(player + FILLER, narrator + FILLER) for player, narrator in turns])
    count = len(scene.messages)
    archive = world.read_scene_world(project, scene)
    language = Settings.read(project.settings_path).language
    last_turn = estimate_tokens(world.world_messages(project, scene, archive, count - 2, count, language=language))
    provider = WorldProvider(lambda sources: analysis())
    endpoints = routes(project, provider, num_ctx=STRUCTURED_OUTPUT_LIMIT + last_turn + 200)
    assert endpoints["POST /analyze"](scene.id).analyzed_messages == count
    batches = list(provider.batches)
    assert batches[0] == 1 and len(batches) > 1
    assert endpoints["POST /analyze"](scene.id).analyzed_messages == count
    assert provider.batches == batches


def test_dismissed_event_cannot_be_restored(project, make_scene):
    scene = make_scene([WAREHOUSE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis(events=[
        {"text": "Milo ha consegnato a Lia una mappa in segreto", "known_by": "present", "message_number": 3,
         "quote": "Nel magazzino Lia riceve"},
    ])))
    event = endpoints["POST /analyze"](scene.id).events[0]
    endpoints["PUT /events/{event_id}"](scene.id, event.id, ProposalReview(status="dismissed"))
    with pytest.raises(AppError):
        endpoints["PUT /events/{event_id}"](scene.id, event.id, ProposalReview(status="approved"))


@pytest.mark.parametrize("edited", [False, True])
def test_newer_proposal_supersedes_only_uncorrected_pending_facts(project, make_scene, edited):
    scene = make_scene([WAREHOUSE])
    replies = iter([
        analysis(characters=[{"name": "Lia", "text": "Lia è nel magazzino con una mappa.", "message_number": 3,
                              "quote": "Nel magazzino Lia riceve"}]),
        analysis(characters=[{"name": "lia", "text": "Lia è tornata al ponte con la mappa.", "message_number": 5,
                              "quote": "Al ponte il consiglio ha raddoppiato le guardie"}]),
    ])
    endpoints = routes(project, WorldProvider(lambda sources: next(replies)))
    original, = endpoints["POST /analyze"](scene.id).facts
    older = (original.text, "dismissed")
    if edited:
        edit = world.WorldFactEdit(text="Lia ha nascosto la mappa nel magazzino.")
        endpoints["PATCH /facts/{fact_id}"](scene.id, original.id, edit)
        older = (edit.text, "pending")
    scene.messages += [Message(role="user", content=BRIDGE[0]), Message(role="assistant", content=BRIDGE[1])]
    project.save(scene)
    state = endpoints["POST /analyze"](scene.id)
    assert [(fact.text, fact.status) for fact in state.facts] == [
        older, ("Lia è tornata al ponte con la mappa.", "pending"),
    ]


def test_markdown_endpoint_matches_the_file(project, make_scene):
    scene = make_scene([WAREHOUSE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis()))
    endpoints["POST /facts/manual"](scene.id, world.ManualFact(kind="location", subject="Valdombra", text="Il ponte è chiuso."))
    text = endpoints["GET /markdown"](scene.id).markdown
    assert text in (world.campaign_dir(project, scene) / "world_state.md").read_text()
    assert "### Valdombra" in text


def test_new_event_repeating_an_earlier_one_is_dismissed(project, make_scene):
    scene = make_scene([WAREHOUSE])
    archive = world.read_scene_world(project, scene)
    archive.events.append(world.WorldEvent(
        id="consegna", text="Milo ha consegnato a Lia una mappa in segreto", known_by="secret", evidence=None, status="approved",
    ))
    world.save_world(project, scene.cards, archive)
    endpoints = routes(project, WorldProvider(
        lambda sources: analysis(events=[{"text": "Milo ha dato a Lia una mappa in privato", "known_by": "secret",
                                          "message_number": 3, "quote": "Nel magazzino Lia riceve"}]),
        unify={"repetitions": [{"new": 2, "earlier": 1}, {"new": 1, "earlier": 2}]},
    ))
    state = endpoints["POST /analyze"](scene.id)
    assert [event.status for event in state.events] == ["approved", "dismissed"]
    assert state.rejected_proposals == 1
    record = json.loads(memory_log_path(project).read_text().splitlines()[-1])
    assert record["task"] == "world-unify"
    assert [outcome["outcome"] for outcome in record["proposals"]] == ["accepted", "rejected"]


@pytest.mark.parametrize("edited_index", [0, 1])
def test_world_deduplication_ignores_comparisons_changed_by_an_edit(project, make_scene, monkeypatch, edited_index):
    scene = make_scene([WAREHOUSE])
    world.save_world(project, scene.cards, world.WorldArchive(events=[event("e1", "Lia ha ricevuto una mappa.")]))
    provider = WorldProvider(
        lambda sources: analysis(events=[{"text": "Milo ha dato una mappa a Lia", "known_by": "secret",
                                          "message_number": 3, "quote": "Nel magazzino Lia riceve"}]),
        unify={"repetitions": [{"new": 2, "earlier": 1}]},
    )
    endpoints = routes(project, provider)
    structured_chat = provider.structured_chat
    revised_text = "I soldati hanno controllato le casse."

    def edit_while_comparing(messages, schema):
        if "first_new" in json.loads(messages[1]["content"]):
            compared = world.read_scene_world(project, scene).events[edited_index]
            endpoints["PATCH /events/{event_id}"](scene.id, compared.id, world.WorldEventEdit(text=revised_text))
        return structured_chat(messages, schema)

    monkeypatch.setattr(provider, "structured_chat", edit_while_comparing)
    state = endpoints["POST /analyze"](scene.id)
    assert [item.status for item in state.events] == ["pending", "pending"]
    assert state.events[edited_index].text == revised_text


def test_archives_with_italian_values_are_read():
    archive = world.WorldArchive.model_validate({
        "events": [{"id": "e1", "text": "Prima", "known_by": "segreto", "evidence": None}],
        "facts": [{"id": "f1", "kind": "luogo", "subject": "Ponte", "text": "Chiuso", "origin": "manual",
                   "created_at": "2026-01-01T00:00:00Z"}],
    })
    assert (archive.events[0].known_by, archive.facts[0].kind) == ("secret", "location")


def test_the_world_state_is_outdated_until_the_last_narrator_turn_is_analyzed(project, make_scene):
    scene = make_scene([WAREHOUSE])
    endpoints = routes(project, WorldProvider(lambda sources: analysis()))
    assert endpoints["GET "](scene.id).outdated
    assert not endpoints["POST /analyze"](scene.id).outdated


def test_a_crowded_scene_keeps_every_character_fact(project, make_scene):
    scene = make_scene([WAREHOUSE])
    names = [f"Png {number}" for number in range(world.MAX_CHARACTER_FACTS)]
    endpoints = routes(project, WorldProvider(lambda sources: analysis(characters=[
        {"name": name, "text": f"{name} è nel magazzino con Lia.", "message_number": 3,
         "quote": "Nel magazzino Lia riceve una mappa."}
        for name in names
    ])))
    assert [fact.subject for fact in endpoints["POST /analyze"](scene.id).facts] == names
