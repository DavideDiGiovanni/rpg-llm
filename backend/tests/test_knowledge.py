from app.world.knowledge import knowledge_section, prior_knowledge, public_face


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
    assert (corvo.home, corvo.known_in, corvo.text) == ("valdombra", None, RUMOR)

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
