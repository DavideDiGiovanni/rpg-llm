from shutil import copytree

import pytest

from app.cards import cards_router
from app.i18n import AppError
from app.storage import CardRequest, LocationRequest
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
