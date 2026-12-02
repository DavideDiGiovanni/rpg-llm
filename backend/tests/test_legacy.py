import asyncio
from zipfile import ZipFile

from app.campaign.transfer import import_archive
from app.core.legacy import migrate_worlds, modern_path
from app.main import create_app


NPC_CARD = "# Lia\n\n## Cosa si sa in giro\n\nVive a: [Ponte](../../luoghi/ponte/luogo.md)\n\n## Rapporti\n\n" \
    "- [Berto](../berto/character.md), fratello: gli vuole bene.\n- [Ada](../../giocatori/ada/player.md), amica: la stima.\n"


def write(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def test_paths_take_the_english_names():
    assert modern_path(("lore.md",)) == ("world.md",)
    assert modern_path(("luoghi", "città", "porto", "luogo.md")) == ("locations", "città", "porto", "card.md")
    assert modern_path(("luoghi", "ordine.json")) == ("locations", "order.json")
    assert modern_path(("personaggi", "lia", "images", "a.png")) == ("characters", "lia", "images", "a.png")
    assert modern_path(("giocatori", "ada", "player.md")) == ("players", "ada", "card.md")
    assert modern_path(("campagne", "c1", "scene", "s1.json")) == ("campaigns", "c1", "scenes", "s1.json")
    assert modern_path(("campagne", "c1", "personaggi", "scene", "memorie.json")) \
        == ("campaigns", "c1", "characters", "scene", "memories.json")
    assert modern_path(("campagne", "c1", "checkpoint", "k1", "stato.json")) \
        == ("campaigns", "c1", "checkpoints", "k1", "world_state.json")
    assert modern_path(("campagne", "c1", "checkpoint", "k1", "scena.json")) \
        == ("campaigns", "c1", "checkpoints", "k1", "scene.json")


def test_startup_moves_the_old_worlds_and_their_links(tmp_path):
    write(tmp_path / "mondi" / "terra", {
        "lore.md": "# Terra", "personaggi/lia/character.md": NPC_CARD,
        "campagne/c1/campagna.json": "{}", "campagne/c1/personaggi/lia/appunti.md": "Note.",
    })
    migrate_worlds(tmp_path)
    world = tmp_path / "worlds" / "terra"
    assert not (tmp_path / "mondi").exists()
    assert (world / "world.md").read_text() == "# Terra"
    assert (world / "campaigns" / "c1" / "campaign.json").is_file()
    assert (world / "campaigns" / "c1" / "characters" / "lia" / "notes.md").read_text() == "Note."
    card = (world / "characters" / "lia" / "card.md").read_text()
    assert "[Ponte](../../locations/ponte/card.md)" in card
    assert "[Berto](../berto/card.md)" in card and "[Ada](../../players/ada/card.md)" in card


def test_startup_leaves_a_world_already_moved(tmp_path):
    write(tmp_path, {"mondi/terra/lore.md": "# Vecchia", "worlds/terra/world.md": "# Nuova"})
    migrate_worlds(tmp_path)
    assert (tmp_path / "mondi" / "terra" / "lore.md").is_file()
    assert (tmp_path / "worlds" / "terra" / "world.md").read_text() == "# Nuova"


def test_an_archive_with_the_old_names_is_imported_in_the_new_layout(project, tmp_path):
    path = tmp_path / "vecchio.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("mondi/terra/lore.md", "# Terra")
        archive.writestr("mondi/terra/luoghi/ponte/luogo.md", "# Ponte")
        archive.writestr("mondi/terra/personaggi/lia/character.md", NPC_CARD)
    result = import_archive(project, path)
    world = project.worlds_dir / "terra"
    assert result.world == "terra" and result.added_files == 3
    assert (world / "locations" / "ponte" / "card.md").is_file()
    assert "(../../locations/ponte/card.md)" in (world / "characters" / "lia" / "card.md").read_text()


def test_the_app_moves_the_old_worlds_when_it_starts_not_when_it_is_created(tmp_path):
    write(tmp_path, {"mondi/terra/lore.md": "# Terra"})
    app = create_app(tmp_path)
    assert (tmp_path / "mondi" / "terra").is_dir()

    async def start() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(start())
    assert (tmp_path / "worlds" / "terra" / "world.md").is_file()
