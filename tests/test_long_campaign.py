from datetime import UTC, datetime

import pytest

import app.memories as memories
from app.context import estimate_tokens
from app.i18n import AppError
from app.provider import Settings
from app.reorganize import ReorganizeRequest, reorganize_router
from app.storage import SceneSelection, StoryDate
from tests.conftest import JsonProvider


def entry(identifier, text, scene, status="approved", **fields):
    return memories.MemoryEntry(
        id=identifier, text=text, source="vissuto in prima persona", session=scene.id, message_numbers=[2],
        evidence=[memories.MemoryEvidence(message_number=2, quote="Lia osserva il ponte")], status=status, **fields,
    )


def routes(router):
    return {(next(iter(route.methods)), route.path): route.endpoint for route in router.routes}


@pytest.fixture
def scene(make_scene):
    return make_scene([("Saluto Lia.", "*Lia osserva il ponte.* «Hai visto Berto al mercato?» *chiede Lia.*")])


@pytest.fixture
def memory_routes(project):
    settings = Settings.read(project.settings_path)
    return routes(memories.memories_router(project, lambda: settings, lambda _profile: None))


def test_scene_names_skip_sentence_starts_and_the_npc(scene):
    names = memories.scene_names(scene, "Valdombra", "Lia")
    assert {"Valdombra", "Berto"} <= names
    assert not {"Lia", "Hai", "Saluto"} & names


def test_pinned_memories_have_their_own_section(scene):
    text = memories.memory_markdown("Lia", [], [
        entry("a", "Milo Ferri ha risarcito Lia", scene, pinned=True),
        entry("b", "Il consiglio ha fissato il pedaggio", scene),
    ])
    assert text.index("## Ricordi importanti\n\nMilo Ferri ha risarcito Lia.") < text.index("## Ricordi\n\nIl consiglio")


def test_light_and_strong_memories_fade_unless_pinned(project, scene):
    then = StoryDate(year=1, season="primavera", day=1)
    archive = memories.MemoryArchive(entries=[
        entry("light", "Berto ha incontrato Lia nel bosco", scene, intensity="light", story_date=then),
        entry("strong", "Berto ha litigato con Lia al mercato", scene, intensity="strong", story_date=then),
        entry("pinned", "Berto ha regalato a Lia un fischietto", scene, intensity="light", story_date=then, pinned=True),
        entry("indelible", "Berto ha colpito Lia al volto", scene, intensity="indelible", story_date=then),
    ])
    memories.save_archive(project, scene, archive)
    session = project.read(scene.id)
    session.date = then.advance(40, "sera")
    context = memories.memory_context(project, session, 1024)
    assert "nel bosco" not in context
    assert all(text in context for text in ("litigato", "fischietto", "colpito"))
    assert memories.scene_view(archive, session).faded == ["light"]


def test_joined_memory_takes_the_strongest_intensity_and_the_latest_date(scene):
    early, late = StoryDate(day=1), StoryDate(day=9)
    joined = memories.joined_traits([
        entry("a", "Berto ha incontrato Lia", scene, intensity="light", story_date=late),
        entry("b", "Berto ha litigato con Lia", scene, intensity="strong", story_date=early),
    ])
    assert joined == {"intensity": "strong", "story_date": late}


def test_context_prefers_pinned_then_pertinent_memories(project, scene):
    archive = memories.MemoryArchive(entries=[
        entry("pinned", "Milo Ferri ha consegnato a Lia un astrolabio", scene, pinned=True),
        entry("pertinent", "Berto ha promesso a Lia un passaggio sul suo carro", scene),
        *[entry(f"routine{index}", f"Un mercante ha pagato il pedaggio numero {index} al ponte", scene)
          for index in range(30)],
    ])
    memories.save_archive(project, scene, archive)
    context = memories.memory_context(project, project.read(scene.id), 200)
    assert "astrolabio" in context
    assert "Berto ha promesso" in context
    assert "numero 29" in context
    assert "numero 0 " not in context
    assert context.index("## Ricordi importanti") < context.index("Berto ha promesso") < context.index("numero 29")


def test_a_large_profile_leaves_room_for_pinned_memories(project, scene):
    now = datetime(2026, 11, 28, tzinfo=UTC)

    def version(identifier, person, text):
        return memories.ProfileVersion(
            id=identifier, person=person, text=text, origin="manual", status="approved", created_at=now,
        )

    absent = [version(f"r{index}", f"Persona{index} Lontana", "Lia ne parla con rispetto e un po' di nostalgia. " * 6)
              for index in range(8)]
    memories.save_archive(project, scene, memories.MemoryArchive(
        entries=[entry("pinned", "Milo Ferri ha consegnato a Lia un astrolabio", scene, pinned=True)],
        profile=[version("now", None, "Lia è la guardia del ponte."), version("berto", "Berto", "Lia si fida di Berto."),
                 *absent],
    ))
    context = memories.memory_context(project, project.read(scene.id), 200)
    assert "Lia è la guardia del ponte." in context
    assert "astrolabio" in context
    assert "Lia si fida di Berto." in context
    assert "Persona7 Lontana" not in context


def test_multi_character_context_keeps_memories_distinct_under_one_budget(project, campaign):
    project.create_cast_card(campaign.world, "characters", "# Berto\n\nIl custode del ponte.")
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia", "berto"]))
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        *[entry(f"f{index}", f"Il mercato ha aperto alle sei per il giorno {index}", scene) for index in range(40)],
        entry("same-id", "Lia nasconde l'astrolabio", scene, pinned=True),
    ]), "lia")
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        entry("same-id", "Berto riconosce la lanterna", scene, pinned=True),
        entry("pending", "Berto riceve una mappa segreta", scene, status="pending"),
    ]), "berto")
    budget = 250
    context = memories.memory_context(project, scene, budget)
    assert estimate_tokens([{"role": "system", "content": context}]) <= budget
    lia, berto = context.split("# Memorie di Berto")
    assert "# Memorie di Lia" in lia and "Lia nasconde l'astrolabio" in lia
    assert "Berto riconosce la lanterna" in berto and "mappa segreta" not in context

    (memories.memory_dir(project, scene, "lia") / "memorie.json").write_text("{")
    assert "Berto riconosce la lanterna" in memories.memory_context(project, scene, budget)


def test_archive_and_restore(project, scene, memory_routes):
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[entry("a", "Berto ha salutato Lia", scene)]))
    review = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}")]
    pin = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}/pin")]
    pin(scene.id, "a", memories.PinRequest(pinned=True))
    with pytest.raises(AppError) as error:
        review(scene.id, "a", memories.EntryReview(status="archived"))
    assert error.value.status_code == 409
    pin(scene.id, "a", memories.PinRequest(pinned=False))
    state = review(scene.id, "a", memories.EntryReview(status="archived"))
    assert state.entries[0].status == "archived"
    assert "Berto ha salutato" not in memories.memory_context(project, project.read(scene.id), 1024)
    with pytest.raises(AppError):
        review(scene.id, "a", memories.EntryReview(status="pending"))
    state = review(scene.id, "a", memories.EntryReview(status="approved"))
    assert state.entries[0].status == "approved"


def test_merge_archives_its_sources_until_undone(project, scene, memory_routes):
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        entry("a", "Berto ha promesso un carro a Lia", scene),
        entry("b", "Berto ha ripetuto la promessa del carro", scene),
        memories.MemoryEntry(
            id="m", text="Berto ha promesso due volte un carro a Lia", source="detto da Berto", evidence=[],
            session=scene.id, message_numbers=[], origin="merge", merged_from=["a", "b"],
        ),
    ]))
    review = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}")]
    state = review(scene.id, "m", memories.EntryReview(status="approved"))
    assert [item.status for item in state.entries] == ["archived", "archived", "approved"]
    state = review(scene.id, "m", memories.EntryReview(status="pending"))
    assert [item.status for item in state.entries] == ["approved", "approved", "pending"]




def test_reorganize_proposes_merges_and_archives_at_once(project, scene, memory_routes):
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        entry("a", "Berto ha promesso un carro a Lia", scene),
        entry("b", "Berto ha ripetuto la promessa del carro", scene),
        entry("c", "Un mercante ha pagato il pedaggio", scene),
        entry("d", "Milo Ferri ha risarcito Lia", scene, pinned=True),
    ]))
    provider = JsonProvider({
        "fusioni": [
            {"numeri": [1, 2], "testo": "Berto ha promesso due volte un carro a Lia", "fonte": "detto da Berto"},
            {"numeri": [2, 3], "testo": "Berto e un mercante sono passati dal ponte", "fonte": "vissuto in prima persona"},
        ],
        "archiviazioni": [{"numero": 3, "motivo": "Pedaggio di routine."}, {"numero": 9, "motivo": "Numero errato."}],
    })
    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: provider))
    result = endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](scene.id)
    assert [item["testo"] for item in provider.requests[0]["ricordi"]] == [
        "Berto ha promesso un carro a Lia", "Berto ha ripetuto la promessa del carro", "Un mercante ha pagato il pedaggio",
    ]
    assert result.rejected_proposals == 2
    merge = result.entries[-1]
    assert (merge.origin, merge.status, merge.merged_from) == ("merge", "pending", ["a", "b"])
    assert (result.entries[2].status, result.entries[2].archive_reason) == ("archived", "Pedaggio di routine.")
    assert result.archived == 1
    review = memory_routes[("PUT", "/api/sessions/{session_id}/memories/{entry_id}")]
    state = review(scene.id, "c", memories.EntryReview(status="approved"))
    assert (state.entries[2].status, state.entries[2].archive_reason) == ("approved", None)


def test_a_proposed_archiving_of_an_older_archive_applies_at_once(project, scene):
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        entry("a", "Un mercante ha pagato il pedaggio", scene, archive_reason="Pedaggio di routine."),
    ]))
    assert memories.read_archive(project, scene).entries[0].status == "archived"


@pytest.mark.parametrize(("count", "requests"), [(30, 0), (31, 1)])
def test_end_scene_reorganizes_only_past_the_threshold(project, scene, count, requests):
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        entry(f"r{index}", f"Un mercante ha pagato il pedaggio numero {index}", scene) for index in range(count)
    ]))
    provider = JsonProvider({"fusioni": [], "archiviazioni": []})
    settings = Settings.read(project.settings_path)
    endpoints = routes(reorganize_router(project, lambda: settings, lambda _profile: provider))
    endpoints[("POST", "/api/sessions/{session_id}/memories/reorganize/analyze")](
        scene.id, ReorganizeRequest(automatic=True),
    )
    assert len(provider.requests) == requests
