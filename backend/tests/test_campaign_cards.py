import asyncio
from pathlib import Path
from shutil import rmtree

import pytest
from PIL import Image

from app.campaign.checkpoints import load_checkpoint, save_checkpoint
from app.campaign.portraits import card_owner, gallery_folder, read_gallery
from app.core.models import CardSource
from app.i18n import AppError
from app.main import create_app


WORLD = CardSource("mondo-senza-nome")


def write_card(project, cards, slug, markdown):
    path = project.cast_dir(cards) / slug / "card.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown, encoding="utf-8")
    return path


def test_a_campaign_plays_its_own_copy_of_each_world_card(project, campaign):
    world_card = project.card_path(WORLD, "lia")
    campaign_card = project.card_path(campaign.cards, "lia")
    assert campaign_card != world_card
    assert campaign_card.read_text(encoding="utf-8") == world_card.read_text(encoding="utf-8")

    world_card.write_text("# Lia\n\nCambiata nel mondo.", encoding="utf-8")
    campaign_card.write_text("# Lia\n\nCambiata nella campagna.", encoding="utf-8")

    assert "Cambiata nella campagna." in project.card(campaign.cards, "lia", "it")
    assert "Cambiata nel mondo." in project.card(WORLD, "lia", "it")


def test_the_campaign_copies_the_world_once_and_ignores_its_later_changes(project, campaign):
    world_dir = project.source_dir(WORLD)
    campaign_dir = project.source_dir(campaign.cards)
    assert (campaign_dir / "world.md").read_bytes() == (world_dir / "world.md").read_bytes()
    opening = Path("locations", "valdombra", "opening.md")
    assert (campaign_dir / opening).read_bytes() == (world_dir / opening).read_bytes()

    write_card(project, WORLD, "berto", "# Berto\n\nIl custode del ponte.")
    project.create_location(WORLD, None, "# Pianbosco\n\nUn villaggio.", "Arrivi a Pianbosco.")
    (world_dir / opening).write_text("Cambiata nel mondo.", encoding="utf-8")

    assert not project.copy_world(campaign)
    assert [entry.id for entry in project.cast(campaign.cards)] == ["lia", "viandante"]
    assert "pianbosco" not in {entry.id for entry in project.locations(campaign.cards)}
    assert project.location_opening(campaign.cards, "valdombra") != "Cambiata nel mondo."


def test_a_campaign_card_takes_no_id_of_the_world(project, campaign):
    write_card(project, WORLD, "berto", "# Berto\n\nIl custode del ponte.")
    with pytest.raises(AppError) as error:
        project.create_cast_card(campaign.cards, "# Berto\n\nUn altro Berto.")
    assert error.value.status_code == 409


def test_the_npcs_created_in_the_campaign_keep_their_portraits_there(project, campaign):
    created = write_card(project, campaign.cards, "berto", "# Berto\n\nIl custode del ponte.")
    (created.parent / "images").mkdir()
    Image.new("RGB", (40, 40), "red").save(created.parent / "images" / "berto.png")

    owner = card_owner(campaign.cards, "berto")
    assert owner.url == f"/api/campaigns/{campaign.id}/characters/berto/portraits"
    assert gallery_folder(project, owner) == created.parent / "images"
    assert [image.name for image in read_gallery(gallery_folder(project, owner), owner).images] == ["berto.png"]

    copied = card_owner(campaign.cards, "lia")
    assert copied.url == f"/api/campaigns/{campaign.id}/characters/lia/portraits"


def test_saves_copy_the_cards_without_the_portraits(project, campaign, make_scene):
    scene = make_scene([("Saluto Lia.", "*Lia osserva il ponte.*")])
    created = write_card(project, campaign.cards, "berto", "# Berto\n\nIl custode del ponte.")
    (created.parent / "images").mkdir()
    Image.new("RGB", (40, 40), "red").save(created.parent / "images" / "berto.png")
    (created.parent / "portraits.json").write_text('{"primary": "berto.png"}\n', encoding="utf-8")

    checkpoint = save_checkpoint(project, scene.id, "manual", "Con Berto")
    saved = project.campaign_dir(campaign.world, campaign.id) / "checkpoints" / checkpoint.id / "characters"
    assert (saved / "berto" / "card.md").is_file() and (saved / "lia" / "card.md").is_file()
    assert not (saved / "berto" / "images").exists() and not (saved / "berto" / "portraits.json").exists()
    assert (saved.parent / "world.md").is_file() and (saved.parent / "locations" / "valdombra" / "opening.md").is_file()

    loaded = load_checkpoint(project, campaign, checkpoint.id).campaign
    folder = project.card_path(loaded.cards, "berto").parent
    assert (folder / "images" / "berto.png").is_file() and (folder / "portraits.json").is_file()
    assert project.location_opening(loaded.cards, "valdombra") == project.location_opening(campaign.cards, "valdombra")


def test_startup_gives_an_older_campaign_a_copy_of_its_world(project, campaign):
    world_images = project.card_path(WORLD, "lia").parent / "images"
    world_images.mkdir()
    Image.new("RGB", (40, 40), "red").save(world_images / "lia.png")
    project.card_path(campaign.cards, "lia").unlink()
    campaign_dir = project.source_dir(campaign.cards)
    (campaign_dir / "world.md").unlink()
    rmtree(campaign_dir / "locations")
    app = create_app(project.root)

    async def start() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(start())
    assert project.card_path(campaign.cards, "lia").is_file()
    assert (project.card_path(campaign.cards, "lia").parent / "images" / "lia.png").is_file()
    assert (campaign_dir / "world.md").is_file() and project.location_opening(campaign.cards, "valdombra")
