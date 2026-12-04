import pytest

from app.core.models import SceneSelection
from app.core.prompts import prompt_text
from app.i18n import AppError


pytestmark = pytest.mark.usefixtures("italian")
def test_worlds_list_their_locations_and_people(project):
    assert [
        (world.name, [entry.name for entry in world.locations + world.characters + world.players])
        for world in project.worlds()
    ] == [("Mondo senza nome", ["Valdombra", "Lia", "Viandante"])]


def test_scenes_are_saved_in_their_campaign(project, campaign):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))
    path = project.worlds_dir / "mondo-senza-nome" / "campaigns" / campaign.id / "scenes" / f"{scene.id}.json"
    assert path.is_file()
    assert project.read(scene.id) == scene
    assert [summary.id for summary in project.summaries()] == [scene.id]


def test_campaign_round_trip(project, campaign):
    assert project.campaign(campaign.id) == campaign
    assert project.campaigns() == [campaign]


def test_scene_takes_world_and_player_from_campaign(project, campaign):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))
    assert (scene.world, scene.player) == ("mondo-senza-nome", "viandante")
    assert scene.messages[0].role == "assistant"
    prompt = project.prompt(scene, "it")
    assert "# Lore del mondo\n# Mondo senza nome" in prompt
    assert "# Luogo della scena\n## Valdombra" in prompt
    assert "Collocazione" not in prompt


@pytest.mark.parametrize("verbosity", ["brief", "balanced", "descriptive"])
def test_narrator_reply_length_follows_the_verbosity_option(project, campaign, verbosity):
    scene = project.create(SceneSelection(campaign=campaign.id, location="valdombra", character="lia"))

    prompt = project.prompt(scene, "it", verbosity=verbosity)

    assert prompt_text(f"length.narrator_turns.{verbosity}", "it") in prompt
    assert "{length}" not in prompt


def test_unknown_campaign_is_not_found(project):
    with pytest.raises(FileNotFoundError):
        project.create(SceneSelection(campaign="missing", location="valdombra", character="lia"))


def test_new_location_is_listed_and_opens_scenes(project, campaign):
    entry = project.create_location(
        "mondo-senza-nome", None, "# Porto Fumo\n\nUn porto di contrabbandieri.", "*La nebbia copre il molo.*",
    )
    assert entry.id == "porto-fumo" and entry.selectable
    assert [location.name for location in project.worlds()[0].locations] == ["Porto Fumo", "Valdombra"]
    scene = project.create(SceneSelection(campaign=campaign.id, location="porto-fumo", character="lia"))
    assert scene.messages[0].content == "*La nebbia copre il molo.*"
    assert "# Luogo della scena\n## Porto Fumo\n\nUn porto di contrabbandieri." in project.prompt(scene, "it")


def test_nested_location_lists_ancestors_without_cards_and_demotes_headings(project, campaign):
    locations = project.location_dir(campaign.world)
    (locations / "regno" / "porto").mkdir(parents=True)
    (locations / "regno" / "porto" / "card.md").write_text("# Porto\n\nIl molo.\n\n## Usanze\n\nSi paga.", encoding="utf-8")
    (locations / "regno" / "porto" / "opening.md").write_text("*Le navi.*", encoding="utf-8")
    scene = project.create(SceneSelection(campaign=campaign.id, location="regno/porto"))
    assert project.scene_location_names(scene) == ["Porto", "Regno"]
    prompt = project.prompt(scene, "it")
    assert "# Luogo della scena\nCollocazione, dal più interno al più esterno: Porto › Regno.\n\n## Porto" in prompt
    assert "### Usanze" in prompt
    assert "Luoghi che contengono" not in prompt


def test_location_without_opening_is_visible_but_cannot_start_a_scene(project, campaign):
    entry = project.create_location(campaign.world, None, "# Città già vista\n\nUna città.", None)
    assert not entry.selectable
    assert entry in project.worlds()[0].locations
    selection = SceneSelection(campaign=campaign.id, location=entry.id, character="lia")
    with pytest.raises(FileNotFoundError):
        project.create(selection)
    assert project.summaries() == []

    opening = project.location_dir(campaign.world) / entry.id / "opening.md"
    opening.touch()
    assert project.location_entry(campaign.world, entry.id).selectable
    assert project.create(selection).messages == []


def test_duplicate_location_is_refused(project):
    with pytest.raises(AppError):
        project.create_location("mondo-senza-nome", None, "# Valdombra\n\nDoppione.", None)
