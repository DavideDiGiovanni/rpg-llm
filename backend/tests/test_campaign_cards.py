import asyncio

import pytest
from PIL import Image

from app.campaign.checkpoints import load_checkpoint, save_checkpoint
from app.campaign.portraits import card_owner, gallery_folder, read_gallery
from app.core.models import CardSource
from app.i18n import AppError
from app.main import create_app


WORLD = CardSource("mondo-senza-nome")


def write_card(project, cards, slug, markdown):
    path = project.cast_dir(cards, "characters") / slug / "card.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(markdown, encoding="utf-8")
    return path


def test_a_campaign_plays_its_own_copy_of_each_world_card(project, campaign):
    world_card = project.card_path(WORLD, "characters", "lia")
    campaign_card = project.card_path(campaign.cards, "characters", "lia")
    assert campaign_card != world_card
    assert campaign_card.read_text(encoding="utf-8") == world_card.read_text(encoding="utf-8")

    world_card.write_text("# Lia\n\nCambiata nel mondo.", encoding="utf-8")
    campaign_card.write_text("# Lia\n\nCambiata nella campagna.", encoding="utf-8")

    assert "Cambiata nella campagna." in project.card(campaign.cards, "characters", "lia", "it")
    assert "Cambiata nel mondo." in project.card(WORLD, "characters", "lia", "it")


def test_a_world_npc_added_later_is_copied_once(project, campaign):
    write_card(project, WORLD, "berto", "# Berto\n\nIl custode del ponte.")

    assert [entry.id for entry in project.campaign_cast(campaign)] == ["berto", "lia"]
    copy = project.card_path(campaign.cards, "characters", "berto")
    copy.write_text("# Berto\n\nOra oste.", encoding="utf-8")
    project.campaign_cast(campaign)
    assert copy.read_text(encoding="utf-8") == "# Berto\n\nOra oste."


def test_a_campaign_card_takes_no_id_of_the_world(project, campaign):
    write_card(project, WORLD, "berto", "# Berto\n\nIl custode del ponte.")
    with pytest.raises(AppError) as error:
        project.create_cast_card(campaign.cards, "characters", "# Berto\n\nUn altro Berto.")
    assert error.value.status_code == 409


def test_player_characters_without_a_campaign_card_are_the_worlds(project, campaign):
    assert project.card_path(campaign.cards, "players", "viandante") == project.card_path(WORLD, "players", "viandante")
    own = project.cast_dir(campaign.cards, "players") / "ada" / "card.md"
    own.parent.mkdir(parents=True)
    own.write_text("# Ada\n\nUna mercante.", encoding="utf-8")
    assert [entry.id for entry in project.cast(campaign.cards, "players")] == ["ada", "viandante"]
    assert project.card_path(campaign.cards, "players", "ada") == own


def test_the_npcs_created_in_the_campaign_keep_their_portraits_there(project, campaign):
    created = write_card(project, campaign.cards, "berto", "# Berto\n\nIl custode del ponte.")
    (created.parent / "images").mkdir()
    Image.new("RGB", (40, 40), "red").save(created.parent / "images" / "berto.png")

    owner = card_owner(project, campaign.cards, "characters", "berto")
    assert owner.url == f"/api/campaigns/{campaign.id}/characters/berto/portraits"
    assert gallery_folder(project, owner) == created.parent / "images"
    assert [image.name for image in read_gallery(gallery_folder(project, owner), owner).images] == ["berto.png"]

    copied = card_owner(project, campaign.cards, "characters", "lia")
    assert copied.url == "/api/worlds/mondo-senza-nome/characters/lia/portraits"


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

    loaded = load_checkpoint(project, campaign, checkpoint.id).campaign
    folder = project.card_path(loaded.cards, "characters", "berto").parent
    assert (folder / "images" / "berto.png").is_file() and (folder / "portraits.json").is_file()


def test_startup_gives_an_older_campaign_the_world_cards(project, campaign):
    project.card_path(campaign.cards, "characters", "lia").unlink()
    app = create_app(project.root)

    async def start() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(start())
    assert project.card_path(campaign.cards, "characters", "lia").is_file()
