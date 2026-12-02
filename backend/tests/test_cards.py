import pytest

from app.campaign.cards import cards_router
from app.i18n import CATALOGS, translate
from tests.conftest import REPOSITORY


@pytest.fixture
def endpoints(project):
    return {(next(iter(route.methods)), route.path): route.endpoint for route in cards_router(project).routes}


def test_every_language_has_the_same_templates():
    templates = REPOSITORY / "config" / "templates"
    names = {language: sorted(path.name for path in (templates / language).iterdir()) for language in CATALOGS}
    assert names["en"] == names["it"] == sorted(f"{name}.md" for name in ("world", "location", "opening", "character", "player"))
    for language in CATALOGS:
        body = (templates / language / "character.md").read_text(encoding="utf-8")
        assert f"\n## {translate(language, 'card.appearance')}\n" in body
        assert f"\n## {translate(language, 'card.personality')}\n" in body


def test_world_lore_reads_the_requested_world(project, endpoints):
    created = project.create_card(project.worlds_dir, "world.md", "# Terre Grigie\n\nUn mondo.")
    lore = endpoints[("GET", "/api/worlds/{world}/lore")]
    assert lore(created.id).markdown == "# Terre Grigie\n\nUn mondo."
    assert "# Terre Grigie" not in lore("mondo-senza-nome").markdown
    with pytest.raises(FileNotFoundError):
        lore("missing")
