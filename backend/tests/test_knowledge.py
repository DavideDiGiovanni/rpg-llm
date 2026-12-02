from app.core.models import CardSource
from app.world.knowledge import knowledge_section, known_reputation, prior_knowledge, public_face


RUMOR = "Un forestiero che gira armato per la città: meglio stargli alla larga."


def add_card(project, slug, markdown):
    folder = project.worlds_dir / "mondo-senza-nome" / "characters" / slug
    folder.mkdir()
    (folder / "card.md").write_text(markdown, encoding="utf-8")


WORLD = CardSource("mondo-senza-nome")


def setup_world(project, cards=WORLD):
    """The cards of the test; a campaign already created has its own copy of Lia's."""
    inn = project.worlds_dir / "mondo-senza-nome" / "locations" / "valdombra" / "locanda"
    inn.mkdir()
    (inn / "card.md").write_text("# Locanda del Ponte\n\nUna locanda sul ponte.", encoding="utf-8")
    lia = project.card_path(cards, "characters", "lia")
    lia.write_text(f"---\nhome: valdombra/locanda\n---\n\n{lia.read_text(encoding='utf-8')}", encoding="utf-8")
    add_card(project, "corvo", (
        "---\nhome: valdombra\nreputation:\n  - place: valdombra\n"
        f"    text: \"{RUMOR}\"\nrelations:\n  - name: Nessuno\n---\n\n# Corvo\n\nCorvo, sicario."
    ))
    add_card(project, "nuovo", "# Nuovo\n\nNuovo, appena arrivato.")


def test_who_lives_inside_the_area_knows_only_the_public_section(project):
    setup_world(project)
    corvo = public_face(project, CardSource("mondo-senza-nome"), "characters", "corvo")
    assert corvo.home == "valdombra" and [entry.text for entry in corvo.fame] == [RUMOR]

    lia = public_face(project, CardSource("mondo-senza-nome"), "characters", "lia")
    assert lia.home == "valdombra/locanda"
    assert prior_knowledge(project, CardSource("mondo-senza-nome"), lia, ["corvo", "nuovo"]) == {"Corvo": RUMOR}

    newcomer = public_face(project, CardSource("mondo-senza-nome"), "characters", "nuovo")
    assert prior_knowledge(project, CardSource("mondo-senza-nome"), newcomer, ["corvo", "lia"]) == {}


def test_the_narrator_learns_who_knows_whom(project, campaign, make_scene):
    setup_world(project, campaign.cards)
    scene = make_scene([])

    section = knowledge_section(project, scene, ["lia", "corvo", "nuovo"], "it")

    assert f"- Lia sa di Corvo soltanto ciò che si dice in giro: «{RUMOR}»" in section
    assert "- Nuovo non conosce la reputazione di Corvo" in section
    assert "- Il personaggio del giocatore non conosce la reputazione di Corvo" in section
    assert "sicario" not in section
    assert "di Lia" not in section and "di Nuovo" not in section


def test_a_relationship_in_the_card_replaces_the_rumor(project, campaign, make_scene):
    setup_world(project, campaign.cards)
    add_card(project, "capo", (
        "---\nhome: valdombra\nrelations:\n  - character: corvo\n    bond: sicario\n    feeling: lo paga bene.\n"
        "---\n\n# Capo\n\nCapo, mandante."
    ))
    scene = make_scene([])

    section = knowledge_section(project, scene, ["capo", "corvo"], "it")

    assert "Capo" not in section.split("\n", 2)[2]


def test_without_public_sections_the_narrator_gets_nothing(project, make_scene):
    scene = make_scene([])

    assert knowledge_section(project, scene, ["lia"], "it") == ""


def test_the_player_reputation_reaches_only_who_lives_where_it_is_told(project, campaign, make_scene):
    setup_world(project, campaign.cards)
    scene = make_scene([])
    card = project.card_path(scene.cards, "players", scene.player)
    card.write_text(
        "---\nreputation:\n  - place: everywhere\n    text: Un viandante dai modi gentili.\n"
        "  - place: valdombra/locanda\n    text: Ha offerto da bere a tutti.\n"
        f"  - place: Rocca perduta\n    text: Nessuno lo sa.\n---\n\n{card.read_text(encoding='utf-8')}",
        encoding="utf-8",
    )

    fame = project.card_data(scene.cards, "players", scene.player).reputation
    assert [(entry.everywhere, entry.place) for entry in fame] == [
        (True, "everywhere"), (False, "valdombra/locanda"), (False, "Rocca perduta"),
    ]
    lia = public_face(project, scene.cards, "characters", "lia")
    newcomer = public_face(project, scene.cards, "characters", "nuovo")
    assert known_reputation(project, scene.cards, lia, scene.player) == (
        "Un viandante dai modi gentili.\n\nHa offerto da bere a tutti."
    )
    assert known_reputation(project, scene.cards, newcomer, scene.player) == "Un viandante dai modi gentili."

    prompt = project.prompt(scene, "it")
    assert "Ovunque: Un viandante dai modi gentili." in prompt
    assert "Ovunque" not in prompt.split("# Personaggio del giocatore: dettagli osservabili")[1].split("# Reputazione")[0]
    assert "Presso chi vive a Locanda del Ponte: Ha offerto da bere a tutti." in prompt
    assert "Presso chi vive a Rocca perduta: Nessuno lo sa." in prompt
    section = knowledge_section(project, scene, ["lia", "nuovo"], "it")
    assert "- Lia conosce la reputazione del personaggio del giocatore: ovunque, Locanda del Ponte." in section
    assert "- Nuovo conosce la reputazione del personaggio del giocatore: ovunque." in section


def test_fame_can_differ_area_by_area(project):
    setup_world(project)
    add_card(project, "oste", (
        "---\nhome: valdombra/locanda\nreputation:\n  - place: valdombra/locanda\n    text: Annacqua il vino.\n"
        "  - place: valdombra\n    text: Tiene la locanda sul ponte.\n"
        "  - place: everywhere\n    text: Ha combattuto in guerra.\n---\n\n# Oste\n\nL'oste."
    ))
    lia = public_face(project, CardSource("mondo-senza-nome"), "characters", "lia")
    corvo = public_face(project, CardSource("mondo-senza-nome"), "characters", "corvo")
    newcomer = public_face(project, CardSource("mondo-senza-nome"), "characters", "nuovo")

    assert prior_knowledge(project, CardSource("mondo-senza-nome"), lia, ["oste"]) == {
        "Oste": "Annacqua il vino.\n\nTiene la locanda sul ponte.\n\nHa combattuto in guerra.",
    }
    assert prior_knowledge(project, CardSource("mondo-senza-nome"), corvo, ["oste"]) == {
        "Oste": "Tiene la locanda sul ponte.\n\nHa combattuto in guerra.",
    }
    assert prior_knowledge(project, CardSource("mondo-senza-nome"), newcomer, ["oste"]) == {"Oste": "Ha combattuto in guerra."}
