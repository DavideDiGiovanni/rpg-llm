from shutil import copytree

import pytest

from app.campaign.cards import cards_router
from tests.conftest import REPOSITORY


@pytest.fixture
def endpoints(project):
    copytree(REPOSITORY / "config" / "templates", project.config_dir / "templates")
    return {(next(iter(route.methods)), route.path): route.endpoint for route in cards_router(project).routes}


def test_templates_are_served(endpoints):
    template = endpoints[("GET", "/api/templates/{kind}")]("personaggio")
    assert template.markdown.startswith("---\n")
    assert "\n# [Nome con cui il narratore lo chiama]\n" in template.markdown


def test_world_lore_reads_the_requested_world(project, endpoints):
    created = project.create_card(project.worlds_dir, "world.md", "# Terre Grigie\n\nUn mondo.")
    lore = endpoints[("GET", "/api/worlds/{world}/lore")]
    assert lore(created.id).markdown == "# Terre Grigie\n\nUn mondo."
    assert "# Terre Grigie" not in lore("mondo-senza-nome").markdown
    with pytest.raises(FileNotFoundError):
        lore("missing")
