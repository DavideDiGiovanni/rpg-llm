import pytest
from PIL import Image

import app.memories as memories
from app.cast import NewLocationOrder, NewOrder, cast_router, intro
from app.i18n import AppError
from app.portraits import portraits_router
from app.storage import LocationRequest, SceneSelection, TimeAdvance


def routes(project):
    return {
        route.path: route.endpoint
        for router in (cast_router(project), portraits_router(project, "characters"))
        for route in router.routes
        if "GET" in route.methods
    }


@pytest.fixture
def portrait(project):
    folder = project.cast_dir("mondo-senza-nome", "characters") / "lia" / "images"
    folder.mkdir()
    Image.new("RGB", (800, 600), "red").save(folder / "lia.png")
    return folder / "lia.png"


def test_intro_is_the_first_paragraph_after_the_title():
    assert intro("Principe Tobia, 25 anni.\n\n## Aspetto\n\nAlto.") == "Principe Tobia, 25 anni."
    assert intro("## Aspetto\n\nAlto.") == "Alto."


def test_cast_counts_scenes_and_approved_memories(project, campaign, make_scene, portrait):
    scene = make_scene([("Saluto Lia.", "*Lia annuisce.*")])
    project.create_cast_card(scene.world, "characters", "# Berto\n\nCustode del ponte.")
    scene.add_character("berto", 2)
    project.save(scene)
    memories.save_archive(project, scene, memories.MemoryArchive(entries=[
        memories.MemoryEntry(id=name, text=f"Lia ricorda il fatto {name}", source="vissuto in prima persona",
                             evidence=[], session=scene.id, message_numbers=[], status=status)
        for name, status in (("a", "approved"), ("b", "approved"), ("c", "pending"))
    ]))
    endpoints = routes(project)
    cast = endpoints["/api/campaigns/{campaign_id}/characters"](campaign.id)
    lia = next(member for member in cast if member.id == "lia")
    assert (lia.name, lia.scenes, lia.memories) == ("Lia", 1, 2)
    assert lia.intro.startswith("Lia è una guardia di Valdombra")
    assert lia.thumbnail == "/api/worlds/mondo-senza-nome/characters/lia/portraits/lia.png/thumbnail"
    assert next(member for member in cast if member.id == "berto").scenes == 1
    assert endpoints["/api/campaigns/{campaign_id}/characters/{character}"](campaign.id, "berto").scenes == 1


def test_sheet_shows_the_profile_in_force(project, campaign, make_scene):
    scene = make_scene([])
    memories.save_archive(project, scene, memories.MemoryArchive(profile=[memories.ProfileVersion(
        id="p", text="Lia ora diffida dei viandanti.", origin="manual", status="approved",
        created_at="2026-01-01T00:00:00Z",
    )]))
    sheet = routes(project)["/api/campaigns/{campaign_id}/characters/{character}"](campaign.id, "lia")
    assert sheet.scenes == 1 and sheet.memories == 0
    assert [version.text for version in sheet.profile] == ["Lia ora diffida dei viandanti."]
    assert sheet.thumbnail is None


def test_thumbnail_is_cached_and_rebuilt_when_the_portrait_changes(project, portrait):
    show = routes(project)["/api/worlds/{world}/characters/{slug}/portraits/{name}/thumbnail"]
    first = show("mondo-senza-nome", "lia", "lia.png").path
    with Image.open(first) as image:
        assert max(image.size) == 160
    assert show("mondo-senza-nome", "lia", "lia.png").path == first
    Image.new("RGB", (300, 900), "blue").save(portrait)
    second = show("mondo-senza-nome", "lia", "lia.png").path
    assert second != first
    assert [path.name for path in second.parent.iterdir()] == [second.name]


def all_routes(project):
    return {
        (method, route.path): route.endpoint
        for route in cast_router(project).routes
        for method in route.methods
    }


def add_location(project, name):
    project.create_location("mondo-senza-nome", LocationRequest(markdown=f"# {name}\n\n{name} è un posto."))


def test_locations_list_scenes_and_opening(project, campaign, make_scene):
    make_scene([])
    endpoints = all_routes(project)
    places = endpoints[("GET", "/api/campaigns/{campaign_id}/locations")](campaign.id)
    assert [(place.id, place.scenes) for place in places] == [("valdombra", 1)]
    assert places[0].intro.startswith("Valdombra è una cittadina")
    sheet = endpoints[("GET", "/api/campaigns/{campaign_id}/locations/{location:path}")](campaign.id, "valdombra")
    assert sheet.opening.startswith("*Sotto la tettoia")


def test_nested_locations_use_folder_paths_and_optional_ancestor_cards(project, campaign):
    location = "valdombra/Città alta/giardino"
    folder = project.location_dir(campaign.world) / location
    folder.mkdir(parents=True)
    (folder / "luogo.md").write_text("# Giardino\n\nAccanto alla torre crescono rose.", encoding="utf-8")
    (folder / "opening.md").write_text("*Il cancello è aperto.*", encoding="utf-8")
    scene = project.create(SceneSelection(campaign=campaign.id, location=location))
    assert scene.messages[0].content == "*Il cancello è aperto.*"
    assert project.read(scene.id).location == location
    prompt = project.prompt(scene)
    assert "# Giardino" in prompt
    assert prompt.count("# Valdombra") == 1
    assert {entry.id for entry in project.worlds()[0].locations} == {"valdombra", location}

    endpoints = all_routes(project)
    list_places = endpoints[("GET", "/api/campaigns/{campaign_id}/locations")]
    order = endpoints[("PUT", "/api/worlds/{world}/locations/order")]
    assert [entry.id for entry in order(campaign.world, NewLocationOrder(ids=["valdombra", location]))] == [
        "valdombra", location,
    ]
    valdombra, garden = list_places(campaign.id)
    assert valdombra.ancestors == [] and valdombra.scenes == 0
    assert garden.id == location and garden.scenes == 1
    assert [(ancestor.id, ancestor.name) for ancestor in garden.ancestors] == [
        ("valdombra", "Valdombra"),
        ("valdombra/Città alta", "Città alta"),
    ]
    sheet = endpoints[("GET", "/api/campaigns/{campaign_id}/locations/{location:path}")](campaign.id, location)
    assert sheet.opening == scene.messages[0].content


def test_saved_order_comes_first_and_new_entries_follow_by_name(project):
    for name in ("Borgo", "Abbazia"):
        add_location(project, name)
    order = all_routes(project)[("PUT", "/api/worlds/{world}/locations/order")]
    saved = order("mondo-senza-nome", NewLocationOrder(ids=["valdombra", "borgo", "abbazia"]))
    assert [entry.id for entry in saved] == ["valdombra", "borgo", "abbazia"]
    add_location(project, "Castello")
    folder = project.location_dir("mondo-senza-nome")
    assert [entry.id for entry in project.entries(folder, "luogo.md")] == ["valdombra", "borgo", "abbazia", "castello"]


def test_order_must_list_every_entry_once(project):
    order = all_routes(project)[("PUT", "/api/worlds/{world}/characters/order")]
    with pytest.raises(AppError) as error:
        order("mondo-senza-nome", NewOrder(ids=["lia", "lia"]))
    assert error.value.status_code == 422
    assert [entry.id for entry in order("mondo-senza-nome", NewOrder(ids=["lia"]))] == ["lia"]


def test_each_scene_chooses_its_player_and_the_campaign_remembers_it(project, campaign):
    project.create_cast_card("mondo-senza-nome", "players", "# Ada\n\nUna mercante di Pianbosco.")
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia", player="ada"))
    assert scene.player == "ada"
    assert project.campaign(campaign.id).player == "ada"
    project.end_scene(scene.id, TimeAdvance(kind="stesso_giorno", moment="sera"))
    assert project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia")).player == "ada"
    heroes = all_routes(project)[("GET", "/api/campaigns/{campaign_id}/players")](campaign.id)
    assert [(hero.id, hero.scenes) for hero in heroes] == [("ada", 2), ("viandante", 0)]
    sheet = all_routes(project)[("GET", "/api/campaigns/{campaign_id}/players/{player}")](campaign.id, "ada")
    assert (sheet.intro, sheet.gallery.images) == ("Una mercante di Pianbosco.", [])
