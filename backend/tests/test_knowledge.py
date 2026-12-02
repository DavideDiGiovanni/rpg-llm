from app.world.knowledge import knowledge_section, known_reputation, prior_knowledge, public_face


RUMOR = "Un forestiero che gira armato per la città: meglio stargli alla larga."


def add_card(project, slug, markdown):
    folder = project.worlds_dir / "mondo-senza-nome" / "personaggi" / slug
    folder.mkdir()
    (folder / "character.md").write_text(markdown, encoding="utf-8")


def setup_world(project):
    inn = project.worlds_dir / "mondo-senza-nome" / "luoghi" / "valdombra" / "locanda"
    inn.mkdir()
    (inn / "luogo.md").write_text("# Locanda del Ponte\n\nUna locanda sul ponte.", encoding="utf-8")
    lia = project.card_path("mondo-senza-nome", "characters", "lia")
    lia.write_text(
        f"{lia.read_text(encoding='utf-8')}\n\n## Cosa si sa in giro\n\nVive a: Locanda del Ponte\n",
        encoding="utf-8",
    )
    add_card(project, "corvo", (
        "# Corvo\n\nCorvo, sicario.\n\n## Cosa si sa in giro\n\n"
        f"Vive a: [Valdombra](../../luoghi/valdombra/luogo.md)\n\n{RUMOR}\n\n## Rapporti\n\n- Nessuno."
    ))
    add_card(project, "nuovo", "# Nuovo\n\nNuovo, appena arrivato.")


def test_who_lives_inside_the_area_knows_only_the_public_section(project):
    setup_world(project)
    corvo = public_face(project, "mondo-senza-nome", "characters", "corvo")
    assert corvo.home == "valdombra" and [entry.text for entry in corvo.fame] == [RUMOR]

    lia = public_face(project, "mondo-senza-nome", "characters", "lia")
    assert lia.home == "valdombra/locanda"
    assert prior_knowledge(project, "mondo-senza-nome", lia, ["corvo", "nuovo"]) == {"Corvo": RUMOR}

    newcomer = public_face(project, "mondo-senza-nome", "characters", "nuovo")
    assert prior_knowledge(project, "mondo-senza-nome", newcomer, ["corvo", "lia"]) == {}


def test_the_narrator_learns_who_knows_whom(project, make_scene):
    setup_world(project)
    scene = make_scene([])

    section = knowledge_section(project, scene, ["lia", "corvo", "nuovo"])

    assert f"- Lia sa di Corvo soltanto ciò che si dice in giro: «{RUMOR}»" in section
    assert "- Nuovo non conosce la reputazione di Corvo" in section
    assert "- Il personaggio del giocatore non conosce la reputazione di Corvo" in section
    assert "sicario" not in section
    assert "di Lia" not in section and "di Nuovo" not in section


def test_a_relationship_in_the_card_replaces_the_rumor(project, make_scene):
    setup_world(project)
    add_card(project, "capo", (
        "# Capo\n\nCapo, mandante.\n\n## Cosa si sa in giro\n\nVive a: Valdombra\n\n"
        "## Rapporti\n\n- [Corvo](../corvo/character.md), sicario: lo paga bene."
    ))
    scene = make_scene([])

    section = knowledge_section(project, scene, ["capo", "corvo"])

    assert "Capo" not in section.split("\n", 2)[2]


def test_without_public_sections_the_narrator_gets_nothing(project, make_scene):
    scene = make_scene([])

    assert knowledge_section(project, scene, ["lia"]) == ""


def test_the_player_reputation_reaches_only_who_lives_where_it_is_told(project, make_scene):
    setup_world(project)
    scene = make_scene([])
    card = project.card_path(scene.world, "players", scene.player)
    card.write_text(
        f"{card.read_text(encoding='utf-8')}\n\n## Cosa si sa in giro\n\nNoto a: ovunque\n\nUn viandante dai modi gentili.\n\n"
        "Noto a: [Locanda del Ponte](../../luoghi/valdombra/locanda/luogo.md)\n\nHa offerto da bere a tutti.\n\n"
        "Noto a: Rocca perduta\n\nNessuno lo sa.",
        encoding="utf-8",
    )

    fame = project.public_card(scene.world, "players", scene.player).fame
    assert [(entry.everywhere, entry.place) for entry in fame] == [(True, None), (False, "valdombra/locanda"), (False, None)]
    lia = public_face(project, scene.world, "characters", "lia")
    newcomer = public_face(project, scene.world, "characters", "nuovo")
    assert known_reputation(project, scene.world, lia, scene.player) == (
        "Un viandante dai modi gentili.\n\nHa offerto da bere a tutti."
    )
    assert known_reputation(project, scene.world, newcomer, scene.player) == "Un viandante dai modi gentili."

    prompt = project.prompt(scene)
    assert "Ovunque: Un viandante dai modi gentili." in prompt
    assert "Noto a" not in prompt.split("# Personaggio del giocatore: dettagli osservabili")[1].split("# Reputazione")[0]
    assert "Presso chi vive a Locanda del Ponte: Ha offerto da bere a tutti." in prompt
    section = knowledge_section(project, scene, ["lia", "nuovo"])
    assert "- Lia conosce la reputazione del personaggio del giocatore: ovunque, Locanda del Ponte." in section
    assert "- Nuovo conosce la reputazione del personaggio del giocatore: ovunque." in section


def test_fame_can_differ_area_by_area(project):
    setup_world(project)
    add_card(project, "oste", (
        "# Oste\n\nL'oste.\n\n## Cosa si sa in giro\n\nVive a: Locanda del Ponte\n\nAnnacqua il vino.\n\n"
        "Noto a: Valdombra\n\nTiene la locanda sul ponte.\n\nNoto a: ovunque\n\nHa combattuto in guerra."
    ))
    lia = public_face(project, "mondo-senza-nome", "characters", "lia")
    corvo = public_face(project, "mondo-senza-nome", "characters", "corvo")
    newcomer = public_face(project, "mondo-senza-nome", "characters", "nuovo")

    assert prior_knowledge(project, "mondo-senza-nome", lia, ["oste"]) == {
        "Oste": "Annacqua il vino.\n\nTiene la locanda sul ponte.\n\nHa combattuto in guerra.",
    }
    assert prior_knowledge(project, "mondo-senza-nome", corvo, ["oste"]) == {
        "Oste": "Tiene la locanda sul ponte.\n\nHa combattuto in guerra.",
    }
    assert prior_knowledge(project, "mondo-senza-nome", newcomer, ["oste"]) == {"Oste": "Ha combattuto in guerra."}
