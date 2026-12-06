import pytest
from PIL import Image

from app.campaign.cast import NewLocationOrder, NewOrder, cast_router
from app.campaign.portraits import portraits_router
from app.campaign.routes import PlayedChoice
from app.core.models import NARRATOR_SEAT, CardSource, ProjectDataError, SceneSelection, TimeAdvance
from app.core.storage import intro
from app.i18n import AppError
from app.main import create_app
from app.memories.archive import save_archive
from app.memories.models import MemoryArchive, MemoryEntry, ProfileVersion
from tests.conftest import all_routes as conftest_routes


pytestmark = pytest.mark.usefixtures("italian")
def routes(project):
    return {
        route.path: route.endpoint
        for router in (cast_router(project), portraits_router(project, "characters", "campaigns"))
        for route in router.routes
        if "GET" in route.methods
    }


@pytest.fixture
def portrait(project, campaign):
    folder = project.cast_dir(campaign.cards) / "lia" / "images"
    folder.mkdir()
    Image.new("RGB", (800, 600), "red").save(folder / "lia.png")
    return folder / "lia.png"


def test_intro_is_the_first_paragraph_after_the_title():
    assert intro("Principe Tobia, 25 anni.\n\n## Aspetto\n\nAlto.") == "Principe Tobia, 25 anni."
    assert intro("## Aspetto\n\nAlto.") == "Alto."


def test_cast_counts_scenes_and_approved_memories(project, campaign, make_scene, portrait):
    scene = make_scene([("Saluto Lia.", "*Lia annuisce.*")])
    project.create_cast_card(scene.cards, "# Berto\n\nCustode del ponte.")
    scene.add_character("berto", 2)
    project.save(scene)
    save_archive(project, scene.cards, scene.character, MemoryArchive(entries=[
        MemoryEntry(id=name, text=f"Lia ricorda il fatto {name}", source="vissuto in prima persona",
                             evidence=[], session=scene.id, message_numbers=[], status=status)
        for name, status in (("a", "approved"), ("b", "approved"), ("c", "pending"))
    ]))
    endpoints = routes(project)
    cast = endpoints["/api/campaigns/{campaign_id}/characters"](campaign.id)
    lia = next(member for member in cast if member.id == "lia")
    assert (lia.name, lia.scenes, lia.memories) == ("Lia", 1, 2)
    assert lia.intro.startswith("Lia è una guardia di Valdombra")
    assert lia.thumbnail == f"/api/campaigns/{campaign.id}/characters/lia/portraits/lia.png/thumbnail"
    berto = next(member for member in cast if member.id == "berto")
    assert (berto.scenes, berto.in_campaign, lia.in_campaign) == (1, True, False)
    assert endpoints["/api/campaigns/{campaign_id}/characters/{character}"](campaign.id, "berto").scenes == 1


def test_sheet_shows_the_profile_in_force(project, campaign, make_scene):
    scene = make_scene([])
    save_archive(project, scene.cards, scene.character, MemoryArchive(profile=[ProfileVersion(
        id="p", person="Viandante", text="Lia ora diffida dei viandanti.", origin="manual", status="approved",
        created_at="2026-01-01T00:00:00Z",
    )]))
    sheet = routes(project)["/api/campaigns/{campaign_id}/characters/{character}"](campaign.id, "lia")
    assert sheet.scenes == 1 and sheet.memories == 0
    assert [version.text for version in sheet.profile] == ["Lia ora diffida dei viandanti."]
    assert sheet.thumbnail is None


def test_thumbnail_is_cached_and_rebuilt_when_the_portrait_changes(project, campaign, portrait):
    show = routes(project)["/api/campaigns/{place}/characters/{slug}/portraits/{name}/thumbnail"]
    first = show(campaign.id, "lia", "lia.png").path
    with Image.open(first) as image:
        assert max(image.size) == 160
    assert show(campaign.id, "lia", "lia.png").path == first
    Image.new("RGB", (300, 900), "blue").save(portrait)
    second = show(campaign.id, "lia", "lia.png").path
    assert second != first
    assert [path.name for path in second.parent.iterdir()] == [second.name]


def all_routes(project):
    return {
        (method, route.path): route.endpoint
        for route in cast_router(project).routes
        for method in route.methods
    }


def add_location(project, places, name):
    project.create_location(places, None, f"# {name}\n\n{name} è un posto.", None)


def test_locations_list_scenes_and_opening(project, campaign, make_scene):
    make_scene([])
    endpoints = all_routes(project)
    places = endpoints[("GET", "/api/campaigns/{campaign_id}/locations")](campaign.id)
    assert [(place.id, place.scenes) for place in places] == [("valdombra", 1)]
    assert places[0].selectable
    assert places[0].intro.startswith("Valdombra è una cittadina")
    sheet = endpoints[("GET", "/api/campaigns/{campaign_id}/locations/{location:path}")](campaign.id, "valdombra")
    assert sheet.opening.startswith("*Sotto la tettoia")


def test_nested_locations_include_description_only_and_playable_branches(project, campaign):
    city = "Città alta"
    castle = f"{city}/castello-reale"
    garden = f"{castle}/giardino"
    locations = project.location_dir(campaign.cards)
    folder = locations / garden
    folder.mkdir(parents=True)
    (locations / city / "card.md").write_text("# Città alta\n\nLe mura dominano la vallata.", encoding="utf-8")
    (locations / castle / "card.md").write_text("# Castello reale\n\nLe torri sono di pietra.", encoding="utf-8")
    (locations / castle / "opening.md").write_text("*Il ponte levatoio scende.*", encoding="utf-8")
    (folder / "opening.md").write_text("*Il cancello è aperto.*", encoding="utf-8")
    scene = project.create(SceneSelection(campaign=campaign.id, location=garden))
    assert scene.messages[0].content == "*Il cancello è aperto.*"
    assert project.read(scene.id).location == garden
    prompt = project.prompt(scene, "it")
    assert (
        "# Luogo della scena\nCollocazione, dal più interno al più esterno: Giardino › Castello reale › Città alta."
        "\n\n## Giardino\n\n## Luoghi che contengono quello della scena"
        "\n\n### Città alta\n\nLe mura dominano la vallata.\n\n### Castello reale\n\nLe torri sono di pietra."
    ) in prompt
    assert "Il ponte levatoio scende" not in prompt
    assert {entry.id: entry.selectable for entry in project.locations(campaign.cards)} == {
        "valdombra": True, city: False, castle: True, garden: True,
    }

    endpoints = all_routes(project)
    list_places = endpoints[("GET", "/api/campaigns/{campaign_id}/locations")]
    order = endpoints[("PUT", "/api/campaigns/{campaign_id}/locations/order")]
    ids = ["valdombra", city, castle, garden]
    assert [entry.id for entry in order(campaign.id, NewLocationOrder(ids=ids))] == ids
    valdombra, city_entry, castle_entry, garden_entry = list_places(campaign.id)
    assert valdombra.ancestors == []
    assert not city_entry.selectable and city_entry.description == "Le mura dominano la vallata."
    assert castle_entry.selectable and castle_entry.description == "Le torri sono di pietra."
    assert garden_entry.name == "Giardino" and garden_entry.scenes == 1
    assert garden_entry.selectable and garden_entry.description == ""
    assert [(ancestor.id, ancestor.name) for ancestor in garden_entry.ancestors] == [
        (city, "Città alta"),
        (castle, "Castello reale"),
    ]
    sheet = endpoints[("GET", "/api/campaigns/{campaign_id}/locations/{location:path}")]
    assert sheet(campaign.id, city).opening == ""
    assert sheet(campaign.id, garden).opening == scene.messages[0].content

    (folder / "opening.md").unlink()
    assert "\n\n## Giardino\n\n" in project.prompt(project.read(scene.id), "it")


def test_saved_order_comes_first_and_new_entries_follow_by_name(project, campaign):
    for name in ("Borgo", "Abbazia"):
        add_location(project, campaign.cards, name)
    order = all_routes(project)[("PUT", "/api/campaigns/{campaign_id}/locations/order")]
    saved = order(campaign.id, NewLocationOrder(ids=["valdombra", "borgo", "abbazia"]))
    assert [entry.id for entry in saved] == ["valdombra", "borgo", "abbazia"]
    add_location(project, campaign.cards, "Castello")
    assert [entry.id for entry in project.locations(campaign.cards)] == ["valdombra", "borgo", "abbazia", "castello"]
    assert [entry.id for entry in project.locations(CardSource(campaign.world))] == ["valdombra"]


def test_order_must_list_every_entry_once(project, campaign):
    order = all_routes(project)[("PUT", "/api/campaigns/{campaign_id}/characters/order")]
    with pytest.raises(AppError) as error:
        order(campaign.id, NewOrder(ids=["lia", "lia"]))
    assert error.value.status_code == 422
    assert [entry.id for entry in order(campaign.id, NewOrder(ids=["viandante", "lia"]))] == ["viandante", "lia"]
    assert [entry.id for entry in project.cast(campaign.cards)] == ["viandante", "lia"]


def app_routes(project):
    return {
        (next(iter(route.methods)), route.path): route.endpoint
        for route in conftest_routes(create_app(project.root)) if hasattr(route, "methods")
    }


def test_the_campaign_keeps_whom_to_play_until_changed_and_not_while_a_scene_is_open(project, campaign, make_scene):
    choose = app_routes(project)[("PUT", "/api/campaigns/{campaign_id}/played")]
    project.create_cast_card(campaign.cards, "# Ada\n\nUna mercante di Pianbosco.")
    assert project.campaign(campaign.id).played is None
    assert choose(campaign.id, PlayedChoice(played="ada")).played == "ada"
    assert project.campaign(campaign.id).played == "ada"
    with pytest.raises(AppError) as error:
        choose(campaign.id, PlayedChoice(played="nessuno"))
    assert error.value.status_code == 404
    assert choose(campaign.id, PlayedChoice(played=NARRATOR_SEAT)).played == NARRATOR_SEAT
    assert choose(campaign.id, PlayedChoice(played="ada")).played == "ada"
    make_scene([])
    with pytest.raises(AppError) as error:
        choose(campaign.id, PlayedChoice(played=None))
    assert error.value.status_code == 409
    assert project.campaign(campaign.id).played == "ada"


def test_a_new_scene_is_played_by_whom_the_campaign_chose(project, campaign, monkeypatch):
    monkeypatch.setattr("app.scenes.routes.adapt_opening", lambda *arguments: arguments[-1])
    endpoints = app_routes(project)
    start = endpoints[("POST", "/api/sessions")]
    endpoints[("PUT", "/api/campaigns/{campaign_id}/played")](campaign.id, PlayedChoice(played="viandante"))
    scene = start(SceneSelection(campaign=campaign.id, location="valdombra", character="lia", played="lia"))
    assert (scene.played, scene.characters) == ("viandante", ["lia", "viandante"])
    project.end_scene(scene.id, TimeAdvance(kind="stesso_giorno", moment="sera"))
    endpoints[("PUT", "/api/campaigns/{campaign_id}/played")](campaign.id, PlayedChoice(played=None))
    nobody = start(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))
    assert (nobody.played, nobody.characters) == (None, ["lia"])
    project.end_scene(nobody.id, TimeAdvance(kind="stesso_giorno", moment="notte"))
    with pytest.raises(AppError) as error:
        project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia", played="lia"))
    assert error.value.status_code == 422


def test_a_scene_played_as_the_narrator_opens_without_a_presentation(project, campaign):
    def adapt_opening(_session, _opening):
        raise AssertionError("the narrator played presents the scene")

    scene = project.create(
        SceneSelection(campaign=campaign.id, location="valdombra", characters=["lia"], played=NARRATOR_SEAT),
        adapt_opening,
    )
    assert (scene.messages, scene.characters, scene.current_seat()) == ([], ["lia"], NARRATOR_SEAT)
    assert scene.opening_notes.location == project.location_opening(campaign.cards, "valdombra")
    assert scene.opening_notes.actions == []


def test_locations_have_galleries_whose_folder_is_not_a_location(project, campaign):
    castle = "Città alta/castello"
    folder = project.location_dir(campaign.cards) / castle
    (folder / "images").mkdir(parents=True)
    (folder / "card.md").write_text("# Castello\n\nLe torri sono di pietra.", encoding="utf-8")
    (folder / "opening.md").write_text("*Il ponte levatoio scende.*", encoding="utf-8")
    Image.new("RGB", (800, 600), "green").save(folder / "images" / "torri.png")
    assert all("images" not in entry.id for entry in project.location_folders(campaign.cards))

    url = f"/api/campaigns/{campaign.id}/locations/Citt%C3%A0%20alta/castello/portraits/torri.png"
    endpoints = all_routes(project)
    places = endpoints[("GET", "/api/campaigns/{campaign_id}/locations")](campaign.id)
    assert next(place for place in places if place.id == castle).thumbnail == f"{url}/thumbnail"
    sheet = endpoints[("GET", "/api/campaigns/{campaign_id}/locations/{location:path}")](campaign.id, castle)
    assert (sheet.gallery.primary, [image.url for image in sheet.gallery.images]) == ("torri.png", [url])

    gallery = {
        route.path: route.endpoint
        for route in portraits_router(project, "locations", "campaigns").routes if "GET" in route.methods
    }["/api/campaigns/{place}/locations/{slug:path}/portraits"]
    assert gallery(campaign.id, castle).primary == "torri.png"
    for missing in ("Città alta", f"{castle}/images"):
        with pytest.raises(AppError) as error:
            gallery(campaign.id, missing)
        assert error.value.status_code == 404


def test_a_location_cannot_be_called_images(project):
    with pytest.raises(ProjectDataError) as error:
        add_location(project, CardSource("mondo-senza-nome"), "Images")
    assert error.value.key == "error.card.reserved_name"
