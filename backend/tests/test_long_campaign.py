import json
from datetime import UTC, datetime

import pytest

from app.core.models import SceneSelection
from app.core.prompts import prompt_text
from app.core.story_time import StoryDate
from app.i18n import AppError
from app.llm.provider import ChatResult, Settings
from app.llm.tokens import estimate_tokens
from app.memories.archive import (
    joined_traits,
    memory_dir,
    memory_markdown,
    read_scene_archive,
    save_archive,
    scene_view,
)
from app.memories.models import EntryReview, MemoryArchive, MemoryEntry, MemoryEvidence, PinRequest, ProfileVersion
from app.memories.narrator import memory_context, memory_selection
from app.memories.reorganize import MAX_ARCHIVES, MAX_MERGES, ReorganizeRequest, reorganize_router
from app.memories.routes import memories_router
from app.scenes.focus import scene_names
from tests.conftest import JsonProvider


def entry(identifier, text, scene, status="approved", **fields):
    return MemoryEntry(
        id=identifier, text=text, source="vissuto in prima persona", session=scene.id, message_numbers=[2],
        evidence=[MemoryEvidence(message_number=2, quote="Lia osserva il ponte")], status=status, **fields,
    )


def routes(router):
    return {(next(iter(route.methods)), route.path): route.endpoint for route in router.routes}


@pytest.fixture
def scene(make_scene):
    return make_scene([("Saluto Lia.", "*Lia osserva il ponte.* «Hai visto Berto al mercato?» *chiede Lia.*")])


@pytest.fixture
def memory_routes(project):
    settings = Settings.read(project.settings_path)
    return routes(memories_router(project, lambda: settings, lambda _profile: None))


def test_scene_names_skip_sentence_starts_and_the_npc(scene):
    names = scene_names(scene, "Valdombra", "Lia")
    assert {"Valdombra", "Berto"} <= names
    assert not {"Lia", "Hai", "Saluto"} & names


def test_pinned_memories_have_their_own_section(scene):
    text = memory_markdown("Lia", [], [
        entry("a", "Milo Ferri ha risarcito Lia", scene, pinned=True),
        entry("b", "Il consiglio ha fissato il pedaggio", scene),
    ], "it")
    assert text.index("## Ricordi importanti\n\nMilo Ferri ha risarcito Lia.") < text.index("## Ricordi\n\nIl consiglio")


def test_light_and_strong_memories_fade_unless_pinned(project, scene):
    then = StoryDate(year=1, season="primavera", day=1)
    archive = MemoryArchive(entries=[
        entry("light", "Berto ha incontrato Lia nel bosco", scene, intensity="light", story_date=then),
        entry("strong", "Berto ha litigato con Lia al mercato", scene, intensity="strong", story_date=then),
        entry("pinned", "Berto ha regalato a Lia un fischietto", scene, intensity="light", story_date=then, pinned=True),
        entry("indelible", "Berto ha colpito Lia al volto", scene, intensity="indelible", story_date=then),
    ])
    save_archive(project, scene.cards, scene.character, archive)
    session = project.read(scene.id)
    session.date = then.advance(40, "sera")
    context = memory_context(project, session, 1024, "it")
    assert "nel bosco" not in context
    assert all(text in context for text in ("litigato", "fischietto", "colpito"))
    assert scene_view(archive, session).faded == ["light"]


def test_joined_memory_takes_the_strongest_intensity_and_the_latest_date(scene):
    early, late = StoryDate(day=1), StoryDate(day=9)
    joined = joined_traits([
        entry("a", "Berto ha incontrato Lia", scene, intensity="light", story_date=late),
        entry("b", "Berto ha litigato con Lia", scene, intensity="strong", story_date=early),
    ])
    assert joined == {"intensity": "strong", "story_date": late}


def test_context_prefers_pinned_then_pertinent_memories(project, scene):
    archive = MemoryArchive(entries=[
        entry("pinned", "Milo Ferri ha consegnato a Lia un astrolabio", scene, pinned=True),
        entry("pertinent", "Berto ha promesso a Lia un passaggio sul suo carro", scene),
        *[entry(f"routine{index}", f"Un mercante ha pagato il pedaggio numero {index} al ponte", scene)
          for index in range(30)],
    ])
    save_archive(project, scene.cards, scene.character, archive)
    context = memory_context(project, project.read(scene.id), 200, "it")
    assert "astrolabio" in context
    assert "Berto ha promesso" in context
    assert "numero 29" in context
    assert "numero 0 " not in context
    assert context.index("## Ricordi importanti") < context.index("Berto ha promesso") < context.index("numero 29")


def test_a_large_profile_leaves_room_for_pinned_memories(project, scene):
    now = datetime(2026, 11, 28, tzinfo=UTC)

    def version(identifier, person, text):
        return ProfileVersion(
            id=identifier, person=person, text=text, origin="manual", status="approved", created_at=now,
        )

    absent = [version(f"r{index}", f"Persona{index} Lontana", "Lia ne parla con rispetto e un po' di nostalgia. " * 6)
              for index in range(8)]
    save_archive(project, scene.cards, scene.character, MemoryArchive(
        entries=[entry("pinned", "Milo Ferri ha consegnato a Lia un astrolabio", scene, pinned=True)],
        profile=[version("berto", "Berto", "Lia si fida di Berto."), *absent],
    ))
    context = memory_context(project, project.read(scene.id), 200, "it")
    assert "astrolabio" in context
    assert "Lia si fida di Berto." in context
    assert "Persona7 Lontana" not in context


def test_multi_character_context_keeps_memories_distinct_under_one_budget(project, campaign):
    project.create_cast_card(campaign.cards, "# Berto\n\nIl custode del ponte.")
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia", "berto"]))
    save_archive(project, scene.cards, "lia", MemoryArchive(entries=[
        *[entry(f"f{index}", f"Il mercato ha aperto alle sei per il giorno {index}", scene) for index in range(40)],
        entry("same-id", "Lia nasconde l'astrolabio", scene, pinned=True),
    ]))
    save_archive(project, scene.cards, "berto", MemoryArchive(entries=[
        entry("same-id", "Berto riconosce la lanterna", scene, pinned=True),
        entry("pending", "Berto riceve una mappa segreta", scene, status="pending"),
    ]))
    budget = 250
    context = memory_context(project, scene, budget, "it")
    assert estimate_tokens([{"role": "system", "content": context}]) <= budget
    lia, berto = context.split("# Memorie di Berto")
    assert "# Memorie di Lia" in lia and "Lia nasconde l'astrolabio" in lia
    assert "Berto riconosce la lanterna" in berto and "mappa segreta" not in context

    (memory_dir(project, scene.cards, "lia") / "memories.json").write_text("{")
    assert "Berto riconosce la lanterna" in memory_context(project, scene, budget, "it")


def test_archive_and_restore(project, scene, memory_routes):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[entry("a", "Berto ha salutato Lia", scene)]))
    review = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}")]
    pin = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}/pin")]
    pin(scene.id, "a", PinRequest(pinned=True))
    with pytest.raises(AppError) as error:
        review(scene.id, "a", EntryReview(status="archived"))
    assert error.value.status_code == 409
    pin(scene.id, "a", PinRequest(pinned=False))
    state = review(scene.id, "a", EntryReview(status="archived"))
    assert state.entries[0].status == "archived"
    assert "Berto ha salutato" not in memory_context(project, project.read(scene.id), 1024, "it")
    with pytest.raises(AppError):
        review(scene.id, "a", EntryReview(status="pending"))
    state = review(scene.id, "a", EntryReview(status="approved"))
    assert state.entries[0].status == "approved"


def test_merge_archives_its_sources_until_undone(project, scene, memory_routes):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        entry("a", "Berto ha promesso un carro a Lia", scene),
        entry("b", "Berto ha ripetuto la promessa del carro", scene),
        MemoryEntry(
            id="m", text="Berto ha promesso due volte un carro a Lia", source="detto da Berto", evidence=[],
            session=scene.id, message_numbers=[], origin="merge", merged_from=["a", "b"],
        ),
    ]))
    review = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}")]
    state = review(scene.id, "m", EntryReview(status="approved"))
    assert [item.status for item in state.entries] == ["archived", "archived", "approved"]
    state = review(scene.id, "m", EntryReview(status="pending"))
    assert [item.status for item in state.entries] == ["approved", "approved", "pending"]




def test_reorganize_proposes_merges_and_archives_at_once(project, scene, memory_routes):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        entry("a", "Berto ha promesso un carro a Lia", scene),
        entry("b", "Berto ha ripetuto la promessa del carro", scene),
        entry("c", "Un mercante ha pagato il pedaggio", scene),
        entry("d", "Milo Ferri ha risarcito Lia", scene, pinned=True),
    ]))
    provider = JsonProvider({
        "merges": [
            {"numbers": [1, 2], "text": "Berto ha promesso due volte un carro a Lia", "source": "detto da Berto"},
            {"numbers": [2, 3], "text": "Berto e un mercante sono passati dal ponte", "source": "vissuto in prima persona"},
        ],
        "archives": [{"number": 3, "reason": "Pedaggio di routine."}, {"number": 9, "reason": "Numero errato."}],
    })
    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: provider))
    result = endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](scene.id)
    assert [item["text"] for item in provider.requests[0]["memories"]] == [
        "Berto ha promesso un carro a Lia", "Berto ha ripetuto la promessa del carro", "Un mercante ha pagato il pedaggio",
    ]
    assert result.rejected_proposals == 2
    merge = result.entries[-1]
    assert (merge.origin, merge.status, merge.merged_from) == ("merge", "pending", ["a", "b"])
    assert (result.entries[2].status, result.entries[2].archive_reason) == ("archived", "Pedaggio di routine.")
    assert result.archived == 1
    review = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}")]
    state = review(scene.id, "c", EntryReview(status="approved"))
    assert (state.entries[2].status, state.entries[2].archive_reason) == ("approved", None)


def test_reorganize_asks_once_to_shorten_an_overlong_merge(project, scene):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        entry("a", "Berto ha promesso un carro a Lia", scene),
        entry("b", "Berto ha ripetuto la promessa del carro", scene),
    ]))
    merge = {"numbers": [1, 2], "text": "Berto ha promesso un carro a Lia. " * 20, "source": "detto da Berto"}
    replies = [
        {"merges": [merge], "archives": []},
        {"merges": [{**merge, "text": "Berto ha promesso due volte un carro a Lia"}], "archives": []},
    ]
    calls = []

    class Provider:
        def structured_chat(self, messages, schema):
            calls.append(messages)
            return ChatResult(content=json.dumps(replies[len(calls) - 1]), done_reason="stop")

    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: Provider()))
    result = endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](scene.id)
    assert len(calls) == 2
    assert "merges.0.text" in calls[1][-1]["content"]
    assert result.entries[-1].text == "Berto ha promesso due volte un carro a Lia"


def test_a_proposed_archiving_of_an_older_archive_applies_at_once(project, scene):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        entry("a", "Un mercante ha pagato il pedaggio", scene, archive_reason="Pedaggio di routine."),
    ]))
    assert read_scene_archive(project, scene).entries[0].status == "archived"


@pytest.mark.parametrize(("count", "requests"), [(30, 0), (31, 1)])
def test_end_scene_reorganizes_only_past_the_threshold(project, scene, count, requests):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        entry(f"r{index}", f"Un mercante ha pagato il pedaggio numero {index}", scene) for index in range(count)
    ]))
    provider = JsonProvider({"merges": [], "archives": []})
    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: provider))
    endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](
        scene.id, ReorganizeRequest(automatic=True),
    )
    assert len(provider.requests) == requests


def test_end_scene_reorganizes_again_only_after_enough_new_memories(project, scene):
    entries = [entry(f"r{index}", f"Un mercante ha pagato il pedaggio numero {index}", scene) for index in range(31)]
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=entries))
    provider = JsonProvider({"merges": [], "archives": []})
    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: provider))

    def end_scene_with_new_memories(count):
        archive = read_scene_archive(project, scene)
        start = len(archive.entries)
        archive.entries += [entry(f"n{start + index}", f"Un viandante è passato al ponte {start + index}", scene)
                            for index in range(count)]
        save_archive(project, scene.cards, scene.character, archive)
        endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](
            scene.id, ReorganizeRequest(automatic=True),
        )
        return len(provider.requests)

    assert end_scene_with_new_memories(0) == 1
    assert end_scene_with_new_memories(14) == 1
    assert end_scene_with_new_memories(1) == 2


def test_reorganize_skips_a_merge_the_player_dismissed(project, scene):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        entry("a", "Berto ha promesso un carro a Lia", scene),
        entry("b", "Berto ha ripetuto la promessa del carro", scene),
        MemoryEntry(
            id="m", text="Berto ha promesso due volte un carro a Lia", source="detto da Berto", evidence=[],
            session=scene.id, message_numbers=[], origin="merge", merged_from=["a", "b"], status="dismissed",
        ),
    ]))
    provider = JsonProvider({"merges": [
        {"numbers": [2, 1], "text": "Lia ha avuto da Berto la promessa di un carro", "source": "detto da Berto"},
    ], "archives": []})
    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: provider))
    result = endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](scene.id)
    assert result.rejected_proposals == 1
    assert [item.status for item in result.entries] == ["approved", "approved", "dismissed"]


def test_reorganize_keeps_the_first_proposals_past_the_limits(project, scene):
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        entry(f"r{index}", f"Un mercante ha pagato il pedaggio numero {index}", scene) for index in range(40)
    ]))
    merges = [{"numbers": [2 * index + 1, 2 * index + 2], "text": f"Due mercanti hanno pagato il pedaggio {index}",
               "source": "vissuto in prima persona"} for index in range(MAX_MERGES + 1)]
    archives = [{"number": 21 + index, "reason": "Pedaggio di routine."} for index in range(MAX_ARCHIVES + 1)]
    provider = JsonProvider({"merges": merges, "archives": archives})
    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: provider))
    result = endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](scene.id)
    assert sum(item.origin == "merge" for item in result.entries) == MAX_MERGES
    assert result.archived == MAX_ARCHIVES


# Memories of the same weight that say nothing of the scene, each with a short line: they crowd a small budget.
CROWD = [
    (f"Nel giorno numero {index} di Valdombra ho portato la legna alla vedova del fabbro e mi sono fermata a lungo.",
     f"Ho portato la legna alla vedova, giorno {index}.")
    for index in range(40)
]


def crowded_archive(project, scene, *extra):
    entries = [entry(f"c{index}", text, scene, gist=gist, intensity="light") for index, (text, gist) in enumerate(CROWD)]
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[*extra, *entries]))


def test_an_old_memory_sharing_words_with_the_scene_enters_without_naming_anyone(project, scene):
    promise = entry("p", "Ho promesso di riparare la ringhiera del ponte prima del prossimo mercato.", scene,
                    intensity="light")
    crowded_archive(project, scene, promise)
    selection = memory_selection(project, project.read(scene.id), 300, "it")
    assert "p" in selection.ids and len(selection.ids) < len(CROWD)


def test_a_strong_memory_comes_before_light_ones(project, scene):
    strong = entry("s", "Il giorno della piena ho visto annegare il mulo del mugnaio.", scene, intensity="strong")
    crowded_archive(project, scene, strong)
    selection = memory_selection(project, project.read(scene.id), 300, "it")
    assert "s" in selection.ids and len(selection.ids) < len(CROWD)


def test_memories_enter_as_short_lines_before_any_detail(project, scene):
    crowded_archive(project, scene)
    budget = 900
    selection = memory_selection(project, project.read(scene.id), budget, "it")
    whole_texts_fitting = budget // estimate_tokens([{"role": "system", "content": CROWD[0][0]}])
    assert len(selection.ids) > whole_texts_fitting
    assert CROWD[0][1] in selection.text and CROWD[0][0] not in selection.text


def test_the_scene_just_closed_enters_as_provisional_memories_until_reviewed(project, make_scene):
    closed = make_scene([("Saluto Lia.", "*Lia annuisce.*")])
    save_archive(project, closed.cards, closed.character, MemoryArchive(entries=[
        entry("a", "Berto mi ha restituito la corda.", closed),
        entry("p", "Milo mi ha confidato che il ponte crollerà.", closed, status="pending"),
        entry("d", "Ho sognato un lupo.", closed, status="dismissed"),
        entry("m", "Berto e Milo mi hanno aiutata.", closed, status="pending", merged_from=["a", "p"]),
    ]))
    following = make_scene([])
    text = memory_selection(project, project.read(following.id), 1024, "it").text
    provisional = prompt_text("memories.provisional", "it")
    assert text.index("Berto mi ha restituito la corda.") < text.index(provisional) < text.index("Milo mi ha confidato")
    assert "Ho sognato un lupo." not in text and "Berto e Milo mi hanno aiutata." not in text

    later = make_scene([])
    assert "Milo mi ha confidato" not in memory_selection(project, project.read(later.id), 1024, "it").text


def test_old_memories_away_from_the_scene_enter_as_their_short_line(project, scene):
    session = project.read(scene.id)
    today = session.date

    def dated_entry(identifier, text, days, gist, **fields):
        date = StoryDate(day=1) if days else today
        return entry(identifier, text, scene, gist=gist, story_date=date, intensity="light", **fields)

    campaign = project.campaign(scene.campaign)
    campaign.date = today.advance(40, today.moment)
    project.save_campaign(campaign)
    session.date = campaign.date
    project.save(session)
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        dated_entry("faded", "Ho perso al mercato una borsa di monete, rovesciata in una pozzanghera.", 40,
                    "Ho perso una borsa di monete."),
        dated_entry("berto", "Berto mi ha restituito la lanterna e abbiamo parlato a lungo del ponte crollato.", 40,
                    "Berto mi ha restituito la lanterna.", pinned=True),
        dated_entry("old", "Ho riparato il tetto della torre con due assi prese al mulino abbandonato.", 40, None),
    ]))
    context = memory_context(project, project.read(scene.id), 1024, "it")
    assert "Ho perso una borsa di monete." in context and "pozzanghera" not in context
    assert "parlato a lungo del ponte crollato" in context
    assert "due assi prese al mulino" not in context
