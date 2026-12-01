from shutil import copytree

import pytest

from app.campaign.cards import cards_router
from app.core import storage
from app.core.models import CardRequest, LocationRequest, MissingFile
from app.i18n import AppError
from tests.conftest import REPOSITORY


@pytest.fixture
def endpoints(project):
    copytree(REPOSITORY / "config" / "templates", project.config_dir / "templates")
    return {(next(iter(route.methods)), route.path): route.endpoint for route in cards_router(project).routes}


def test_templates_are_served(endpoints):
    template = endpoints[("GET", "/api/templates/{kind}")]("personaggio")
    assert template.markdown.startswith("# [Nome con cui il narratore lo chiama]")


def test_world_lore_reads_the_requested_world(endpoints):
    created = endpoints[("POST", "/api/worlds")](CardRequest(markdown="# Terre Grigie\n\nUn mondo."))
    lore = endpoints[("GET", "/api/worlds/{world}/lore")]
    assert lore(created.id).markdown == "# Terre Grigie\n\nUn mondo."
    assert "# Terre Grigie" not in lore("mondo-senza-nome").markdown
    with pytest.raises(FileNotFoundError):
        lore("missing")


def test_new_character_is_named_after_its_title(project, endpoints):
    entry = endpoints[("POST", "/api/worlds/{world}/characters")](
        "mondo-senza-nome", CardRequest(markdown="# Brenna\n\nLocandiera del Cervo."),
    )
    assert (entry.id, entry.name) == ("brenna", "Brenna")
    path = project.card_path("mondo-senza-nome", "characters", "brenna")
    assert path.read_text() == "# Brenna\n\nLocandiera del Cervo.\n"
    assert "brenna" in [character.id for character in project.cast("mondo-senza-nome", "characters")]


def test_new_world_and_player(project, endpoints):
    assert endpoints[("POST", "/api/worlds")](CardRequest(markdown="# Terre Grigie\n\nUn mondo.")).id == "terre-grigie"
    add_player = endpoints[("POST", "/api/worlds/{world}/players")]
    assert add_player("terre-grigie", CardRequest(markdown="# Ada\n\nUna viandante.")).id == "ada"
    assert project.card_path("terre-grigie", "players", "ada").is_file()
    assert project.cast("mondo-senza-nome", "players")[0].id == "viandante"


@pytest.mark.parametrize(("markdown", "status"), [
    ("# Lia\n\nUn doppione.", 409),
    ("Una scheda senza titolo.", 422),
    ("# !!!\n\nNessuna lettera.", 422),
])
def test_invalid_cards_are_refused(endpoints, markdown, status):
    with pytest.raises(AppError) as error:
        endpoints[("POST", "/api/worlds/{world}/characters")]("mondo-senza-nome", CardRequest(markdown=markdown))
    assert error.value.status_code == status


def test_location_route_reports_conflicts(endpoints):
    add = endpoints[("POST", "/api/worlds/{world}/locations")]
    assert add("mondo-senza-nome", LocationRequest(markdown="# Rocca Serra\n\nUna fortezza.")).id == "rocca-serra"
    with pytest.raises(AppError) as error:
        add("mondo-senza-nome", LocationRequest(markdown="# Rocca Serra\n\nUna fortezza."))
    assert error.value.status_code == 409


def test_location_route_creates_in_the_selected_folder(project, endpoints):
    world = "mondo-senza-nome"
    root = project.location_dir(world)
    parent = "valdombra/Centro storico"
    (root / parent).mkdir()
    add = endpoints[("POST", "/api/worlds/{world}/locations")]
    folders = endpoints[("GET", "/api/worlds/{world}/location-folders")]
    request = LocationRequest(markdown="# Rocca Serra\n\nUna fortezza.", opening="Il ponte si abbassa.", parent=parent)

    city, empty = folders(world)
    assert (city.id, city.has_description, city.selectable) == ("valdombra", True, True)
    assert (empty.id, empty.has_description, empty.selectable) == (parent, False, False)
    assert add(world, LocationRequest(markdown=request.markdown)).id == "rocca-serra"
    entry = add(world, request)
    assert (entry.id, entry.name, entry.selectable) == (f"{parent}/rocca-serra", "Rocca Serra", True)
    assert entry in project.locations(world)
    assert project.location_opening(world, entry.id) == request.opening
    with pytest.raises(AppError) as error:
        add(world, request)
    assert error.value.status_code == 409


def test_location_route_adds_files_to_an_existing_folder_without_replacing_them(project, endpoints):
    world = "mondo-senza-nome"
    folder = project.location_dir(world) / "valdombra" / "rocca-serra"
    folder.mkdir()
    add = endpoints[("POST", "/api/worlds/{world}/locations")]
    parent = "valdombra/rocca-serra"

    described = add(world, LocationRequest(parent=parent, create_new=False, markdown="Una fortezza.", playable=False))
    assert (described.id, described.selectable) == (parent, False)
    assert (folder / "luogo.md").read_text(encoding="utf-8") == "Una fortezza.\n"
    playable = add(world, LocationRequest(parent=parent, create_new=False, playable=True))
    assert (playable.id, playable.selectable) == (parent, True)
    assert (folder / "opening.md").read_bytes() == b""

    with pytest.raises(AppError) as error:
        add(world, LocationRequest(parent=parent, create_new=False, playable=True, opening="Da sovrascrivere."))
    assert error.value.status_code == 409
    assert (folder / "luogo.md").read_text(encoding="utf-8") == "Una fortezza.\n"
    assert (folder / "opening.md").read_bytes() == b""


def test_new_location_can_have_an_empty_opening(project, endpoints):
    world = "mondo-senza-nome"
    add = endpoints[("POST", "/api/worlds/{world}/locations")]
    entry = add(world, LocationRequest(markdown="# Rocca Serra", playable=True))
    assert entry.selectable
    assert project.location_opening(world, entry.id) == ""


def test_location_route_rolls_back_its_own_files_on_a_late_conflict(project, endpoints, monkeypatch):
    world = "mondo-senza-nome"
    folder = project.location_dir(world) / "valdombra" / "rocca-serra"
    folder.mkdir()
    original_write = storage.write_atomically

    def create_conflict(root, path, data, **kwargs):
        if path.name == "opening.md":
            path.write_bytes(b"Apertura concorrente.")
        return original_write(root, path, data, **kwargs)

    monkeypatch.setattr(storage, "write_atomically", create_conflict)
    add = endpoints[("POST", "/api/worlds/{world}/locations")]
    request = LocationRequest(parent="valdombra/rocca-serra", create_new=False, markdown="Una fortezza.", playable=True)
    with pytest.raises(AppError) as error:
        add(world, request)
    assert error.value.status_code == 409
    assert not (folder / "luogo.md").exists()
    assert (folder / "opening.md").read_bytes() == b"Apertura concorrente."


def test_location_route_rejects_a_missing_destination(project, endpoints):
    world = "mondo-senza-nome"
    add = endpoints[("POST", "/api/worlds/{world}/locations")]
    with pytest.raises(MissingFile):
        add(world, LocationRequest(markdown="# Rocca Serra\n\nUna fortezza.", parent="valdombra/perso"))
    assert not (project.location_dir(world) / "valdombra/perso").exists()


def test_location_route_rejects_a_link_outside_the_location_tree(project, endpoints):
    world = "mondo-senza-nome"
    root = project.location_dir(world)
    outside = root.parent / "altro"
    outside.mkdir()
    try:
        (root / "altro").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Directory symlinks are not available.")
    add = endpoints[("POST", "/api/worlds/{world}/locations")]
    with pytest.raises(MissingFile):
        add(world, LocationRequest(markdown="# Rocca Serra\n\nUna fortezza.", parent="altro"))
    assert not list(outside.iterdir())
