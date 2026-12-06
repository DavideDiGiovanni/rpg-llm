from datetime import UTC, datetime

import pytest

from app.campaign.checkpoints import remap_memories
from app.i18n import AppError
from app.llm.provider import Settings
from app.memories.archive import memory_dir, read_archive, save_archive
from app.memories.models import (
    ManualMemory,
    ManualProfile,
    MemoryArchive,
    MemoryEdit,
    MemoryEntry,
    PinRequest,
    ProfileVersion,
)
from app.memories.routes import KeptStatus, campaign_memories_router
from tests.test_memories import LONG_SCENE


def routes(project):
    settings = Settings.read(project.settings_path)
    router = campaign_memories_router(project, lambda: settings)
    prefix = router.prefix
    return {
        f"{method} {route.path.removeprefix(prefix).lstrip('/')}": route.endpoint
        for route in router.routes for method in route.methods
    }


def entry(identifier, text, status="approved", **fields):
    return MemoryEntry(**{
        "id": identifier, "text": text, "source": "vissuto", "evidence": [], "session": None, "message_numbers": [],
        "origin": "manual", "status": status, **fields,
    })


def manual(text="Lia ricorda il fiume in piena", **fields):
    return ManualMemory(text=text, source="vissuto", intensity="strong", **fields)


def stored(project, campaign, character="lia"):
    return read_archive(project, campaign.cards, character)


def test_memories_are_read_without_a_scene_and_fade_by_the_campaign_date(project, campaign):
    old = campaign.date
    campaign.date = old.advance(200, old.moment)
    project.save_campaign(campaign)
    save_archive(project, campaign.cards, "lia", MemoryArchive(entries=[
        entry("old", "Lia ha perso una moneta al mercato", intensity="light", story_date=old),
        entry("kept", "Lia ha giurato fedeltà alla guardia"),
    ]))
    state = routes(project)["GET "](campaign.id, "lia")
    assert [item.id for item in state.entries] == ["old", "kept"]
    assert state.faded == ["old"] and state.analyzed_messages == 0


def test_memory_added_without_a_scene_takes_the_campaign_date(project, campaign):
    add = routes(project)["POST manual"]
    added, = add(campaign.id, "lia", manual()).entries
    assert (added.session, added.message_numbers, added.evidence) == (None, [], [])
    assert (added.status, added.origin, added.story_date) == ("approved", "manual", campaign.date)
    assert "Lia ricorda il fiume in piena." in (memory_dir(project, campaign.cards, "lia") / "memories.md").read_text()
    with pytest.raises(AppError) as error:
        add(campaign.id, "lia", manual())
    assert error.value.status_code == 409


def test_memory_added_with_a_scene_and_a_message(project, campaign, make_scene):
    scene = make_scene(LONG_SCENE)
    add = routes(project)["POST manual"]
    on_reply = add(campaign.id, "lia", manual(session=scene.id, message=2)).entries[-1]
    assert (on_reply.session, on_reply.message_numbers, on_reply.evidence) == (scene.id, [3], [])
    assert on_reply.story_date == scene.date_at(3)
    in_scene = add(campaign.id, "lia", manual("Lia ha visto il viandante al ponte", session=scene.id)).entries[-1]
    assert (in_scene.session, in_scene.message_numbers, in_scene.story_date) == (scene.id, [], scene.date)
    # The player's message is not a reply in which Lia lives the fact; a quote belongs only to the scene's panel.
    for wrong in (manual("Lia ha sentito una voce", session=scene.id, message=1),
                  manual("Lia ha sentito una voce", message=2),
                  manual("Lia ha sentito una voce", session=scene.id, message=2, quote="Vai alla Taverna del Falco")):
        with pytest.raises(AppError) as error:
            add(campaign.id, "lia", wrong)
        assert error.value.status_code == 422


def test_memory_added_in_a_scene_without_the_character_is_refused(project, campaign, make_scene):
    scene = make_scene(LONG_SCENE)
    scene.characters, scene.character_starts, scene.played, scene.turn_order = ["lia"], {"lia": 0}, None, None
    project.save(scene)
    with pytest.raises(AppError) as error:
        routes(project)["POST manual"](campaign.id, "viandante", manual(session=scene.id))
    assert error.value.status_code == 422


def test_memory_is_edited_pinned_archived_and_restored(project, campaign):
    save_archive(project, campaign.cards, "lia", MemoryArchive(entries=[
        entry("a", "Lia ha giurato fedeltà alla guardia"), entry("p", "Lia aspetta una risposta", status="pending"),
    ]))
    endpoints = routes(project)
    edited = endpoints["PUT {entry_id}/text"](
        campaign.id, "lia", "a", MemoryEdit(text="Lia ha giurato fedeltà al capitano", source="vissuto"),
    ).entries[0]
    assert edited.text == "Lia ha giurato fedeltà al capitano" and edited.edited_by_hand
    assert endpoints["PUT {entry_id}/pin"](campaign.id, "lia", "a", PinRequest(pinned=True)).entries[0].pinned
    endpoints["PUT {entry_id}/pin"](campaign.id, "lia", "a", PinRequest(pinned=False))
    archive = endpoints["PUT {entry_id}"]
    assert archive(campaign.id, "lia", "a", KeptStatus(status="archived")).entries[0].status == "archived"
    assert archive(campaign.id, "lia", "a", KeptStatus(status="approved")).entries[0].status == "approved"
    # A pending proposal is reviewed in the scene.
    with pytest.raises(AppError) as error:
        archive(campaign.id, "lia", "p", KeptStatus(status="approved"))
    assert error.value.status_code == 409


def test_deleted_memory_leaves_rewrites_and_pending_merges(project, campaign):
    save_archive(project, campaign.cards, "lia", MemoryArchive(
        entries=[
            entry("a", "Lia ha giurato fedeltà alla guardia"), entry("b", "Lia ha visto il capitano partire"),
            entry("m", "Lia ha giurato e ha visto partire", status="pending", origin="merge", merged_from=["a", "b"]),
        ],
        rewrite_examined=["a", "b"],
    ))
    routes(project)["DELETE {entry_id}"](campaign.id, "lia", "a")
    archive = stored(project, campaign)
    assert [(item.id, item.status) for item in archive.entries] == [("b", "approved"), ("m", "dismissed")]
    assert archive.rewrite_examined == ["b"]


def test_deleted_merge_takes_its_sources_with_it(project, campaign):
    save_archive(project, campaign.cards, "lia", MemoryArchive(entries=[
        entry("a", "Lia ha giurato fedeltà alla guardia", status="archived"),
        entry("b", "Lia ha visto il capitano partire", status="archived"),
        entry("c", "Lia conosce il fiume", status="archived"),
        entry("m", "Lia ha giurato e ha visto partire", origin="merge", merged_from=["a", "b"]),
    ]))
    remove = routes(project)["DELETE {entry_id}"]
    assert [item.id for item in remove(campaign.id, "lia", "m").entries] == ["c"]
    save_archive(project, campaign.cards, "lia", MemoryArchive(entries=[entry("p", "Lia aspetta", status="pending")]))
    with pytest.raises(AppError) as error:
        remove(campaign.id, "lia", "p")
    assert error.value.status_code == 409


def test_profile_is_written_and_a_section_deleted_with_every_version(project, campaign):
    endpoints = routes(project)
    add = endpoints["POST profile/manual"]
    add(campaign.id, "lia", ManualProfile(person="Milo Ferri", bond="amico", text="Milo è il suo compagno di ronda."))
    archive = stored(project, campaign)
    archive.profile += [
        ProfileVersion(
            id="pending", person="Milo Ferri", text="Milo la delude spesso.", origin="model", created_at=datetime.now(UTC),
        ),
        # A «who they are now» section of an older archive.
        ProfileVersion(
            id="now", text="Lia è una guardia scrupolosa e riservata.", origin="manual", status="approved",
            created_at=datetime.now(UTC),
        ),
    ]
    save_archive(project, campaign.cards, "lia", archive)
    remove = endpoints["DELETE profile/sections"]
    assert [version.person for version in remove(campaign.id, "lia", "Milo Ferri").profile] == [None]
    assert remove(campaign.id, "lia", None).profile == []
    with pytest.raises(AppError) as error:
        remove(campaign.id, "lia", None)
    assert error.value.status_code == 404


def test_character_played_has_memories_and_the_narrator_none(project, campaign):
    get = routes(project)["GET "]
    assert routes(project)["POST manual"](campaign.id, "viandante", manual("Il viandante ricorda la strada")).entries
    assert get(campaign.id, "viandante").entries[0].text == "Il viandante ricorda la strada"
    for character in ("@narrator", "nessuno"):
        with pytest.raises(AppError) as error:
            get(campaign.id, character)
        assert error.value.status_code == 404


def test_checkpoints_keep_memories_without_a_scene():
    archive = MemoryArchive(entries=[entry("a", "Lia ha giurato fedeltà alla guardia")])
    remap_memories(archive, {"old": "new"})
    assert archive.entries[0].session is None


def test_the_prompt_view_tells_which_memories_the_next_turn_receives(project, campaign, make_scene):
    prompt = routes(project)["GET prompt"]
    assert prompt(campaign.id, "lia") is None
    save_archive(project, campaign.cards, "lia", MemoryArchive(entries=[
        entry(f"m{number}", f"Lia ha contato {number} sacchi di grano nel magazzino del porto vecchio, uno per uno.")
        for number in range(60)
    ]))
    scene = make_scene(LONG_SCENE)

    view = prompt(campaign.id, "lia")

    assert (view.session, view.present) == (scene.id, True)
    assert 0 < len(view.ids) < 60 and view.tokens <= view.budget
