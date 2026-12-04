import asyncio
from zipfile import ZipFile

from app.campaign.transfer import import_archive
from app.core.legacy import migrate_card_data, migrate_player_cards, migrate_world_cards, migrate_worlds, modern_path
from app.core.models import CardSource
from app.core.storage import Project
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
    # The card's data moves into its front matter, with the location by id.
    assert (world / "characters" / "lia" / "card.md").read_text().startswith("---\nhome: ponte\n")


def test_the_app_moves_the_old_worlds_when_it_starts_not_when_it_is_created(tmp_path):
    write(tmp_path, {
        "mondi/terra/lore.md": "# Terra", "mondi/terra/luoghi/ponte/luogo.md": "# Ponte",
        "mondi/terra/personaggi/lia/character.md": NPC_CARD,
    })
    app = create_app(tmp_path)
    assert (tmp_path / "mondi" / "terra").is_dir()

    async def start() -> None:
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(start())
    assert (tmp_path / "worlds" / "terra" / "world.md").is_file()
    assert (tmp_path / "worlds" / "terra" / "characters" / "lia" / "card.md").read_text().startswith("---\nhome: ponte\n")


OLD_CARD = """# Oste

L'oste del ponte.

## Carattere

Burbero.

Debolezza: beve
troppo.

Modo di parlare: a monosillabi.

## Cosa si sa in giro

Vive a: [Locanda](../../locations/valdombra/locanda/card.md)

Annacqua il vino.

Noto a: Valdombra

Tiene la locanda.

Noto a: ovunque

Ha combattuto in guerra.

Noto a: Rocca perduta

Nessuno lo sa.

## Rapporti

- [Lia](../lia/card.md) e Viandante, cliente: li tratta bene.
- Sua madre, sarta: le manca.
Altri parenti lontani.

## Passato

Ha servito il conte.
"""


def add_inn(project):
    inn = project.location_dir(CardSource("mondo-senza-nome")) / "valdombra" / "locanda"
    inn.mkdir()
    (inn / "card.md").write_text("# Locanda\n\nUna locanda.", encoding="utf-8")


def test_an_old_card_moves_its_data_into_the_front_matter(project):
    add_inn(project)
    card = project.cast_dir(CardSource("mondo-senza-nome")) / "oste" / "card.md"
    write(card.parent, {"card.md": OLD_CARD})
    backup = project.root / "backup"

    migrate_world_cards(project, "mondo-senza-nome", backup)

    assert card.read_text(encoding="utf-8") == """---
home: valdombra/locanda
reputation:
  - place: valdombra/locanda
    text: Annacqua il vino.
  - place: valdombra
    text: Tiene la locanda.
  - place: everywhere
    text: Ha combattuto in guerra.
  - place: Rocca perduta
    text: Nessuno lo sa.
weakness: beve troppo.
speech: a monosillabi.
relations:
  - character: lia
    bond: cliente
    feeling: li tratta bene.
  - character: viandante
    bond: cliente
    feeling: li tratta bene.
  - name: Sua madre
    bond: sarta
    feeling: le manca.
---

# Oste

L'oste del ponte.

## Carattere

Burbero.

## Rapporti

Altri parenti lontani.

## Passato

Ha servito il conte.
"""
    assert (backup / "mondo-senza-nome" / "characters" / "oste" / "card.md").read_text(encoding="utf-8") == OLD_CARD
    # Converted cards are left alone, and so are cards without data to move.
    converted = card.read_text(encoding="utf-8")
    migrate_world_cards(project, "mondo-senza-nome", project.root / "again")
    assert card.read_text(encoding="utf-8") == converted and not (project.root / "again").exists()


def test_the_first_card_format_means_the_text_of_the_wider_area(project):
    add_inn(project)
    card = project.card_path(CardSource("mondo-senza-nome"), "viandante")
    card.write_text("# Viandante\n\n## Cosa si sa in giro\n\nVive a: Locanda\nNoto a: Valdombra\n\nUn viandante.\n")

    migrate_world_cards(project, "mondo-senza-nome")

    data = project.card_data(CardSource("mondo-senza-nome"), "viandante")
    assert data.home == "valdombra/locanda"
    assert [(entry.place, entry.text) for entry in data.reputation] == [("valdombra", "Un viandante.")]


def test_startup_keeps_a_copy_of_each_converted_card(project):
    card = project.card_path(CardSource("mondo-senza-nome"), "lia")
    old = card.read_text(encoding="utf-8")
    card.write_text(f"{old}\n\n## Carattere\n\nDebolezza: si fida troppo.\n", encoding="utf-8")

    migrate_card_data(Project(project.root))

    copies = list((project.root / ".local" / "migrations").glob("*/mondo-senza-nome/characters/lia/card.md"))
    assert len(copies) == 1 and "Debolezza" in copies[0].read_text(encoding="utf-8")
    assert project.card_data(CardSource("mondo-senza-nome"), "lia").weakness == "si fida troppo."


def test_startup_moves_the_player_cards_among_the_characters(project):
    world = project.worlds_dir / "mondo-senza-nome"
    write(world / "players", {
        "ada/card.md": "---\nhome: valdombra\n---\n\n# Ada\n\nUn mantello rosso.\n",
        "ada/images/a.png": "png",
        # Lia is already a character: the player card takes another id.
        "lia/card.md": "# Lia la viandante\n\nUno zaino.\n",
        "order.json": '["lia", "ada"]',
    })
    berto = world / "characters" / "berto" / "card.md"
    write(berto.parent, {"card.md": "---\nrelations:\n  - player: ada\n    bond: amica\n  - player: lia\n---\n\n# Berto\n"})

    migrate_player_cards(project, "it")

    assert not (world / "players").exists()
    assert (world / "characters" / "ada" / "images" / "a.png").is_file()
    assert (world / "characters" / "ada" / "card.md").read_text(encoding="utf-8") == (
        "---\nhome: valdombra\n---\n\n# Ada\n\n## Aspetto\n\nUn mantello rosso.\n"
    )
    assert project.card_body(CardSource("mondo-senza-nome"), "lia-2").startswith("# Lia la viandante\n\n## Aspetto")
    assert [relation.character for relation in project.card_data(CardSource("mondo-senza-nome"), "berto").relations] \
        == ["ada", "lia-2"]
    assert [entry.id for entry in project.cast(CardSource("mondo-senza-nome"))] == ["ada", "berto", "lia", "lia-2", "viandante"]
