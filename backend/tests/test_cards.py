import pytest

from app.campaign.cards import cards_router
from app.core.models import CardSource
from app.i18n import CATALOGS, translate
from tests.conftest import REPOSITORY


@pytest.fixture
def endpoints(project):
    return {(next(iter(route.methods)), route.path): route.endpoint for route in cards_router(project).routes}


def test_every_language_has_the_same_templates():
    templates = REPOSITORY / "config" / "templates"
    names = {language: sorted(path.name for path in (templates / language).iterdir()) for language in CATALOGS}
    assert names["en"] == names["it"] == sorted(f"{name}.md" for name in ("world", "location", "opening", "character"))
    for language in CATALOGS:
        body = (templates / language / "character.md").read_text(encoding="utf-8")
        assert f"\n## {translate(language, 'card.appearance')}\n" in body
        assert f"\n## {translate(language, 'card.personality')}\n" in body


def test_the_lore_is_the_campaigns_copy_of_its_world(project, campaign, endpoints):
    lore = endpoints[("GET", "/api/campaigns/{campaign_id}/lore")]
    world = project.source_dir(CardSource(campaign.world)) / "world.md"
    original = world.read_text(encoding="utf-8").strip()
    world.write_text("# Terre Grigie\n\nCambiato nel mondo.", encoding="utf-8")
    assert lore(campaign.id).markdown == original
    with pytest.raises(FileNotFoundError):
        lore("missing")
