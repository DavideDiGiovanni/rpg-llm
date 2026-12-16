from shutil import copytree

import pytest

from app.core.models import CardSource
from app.i18n import AppError
from app.memories.archive import read_archive
from app.world.aliases import CardLink, campaign_people, read_aliases
from app.world.editor import (
    CardSection,
    CharacterForm,
    FameForm,
    LoreForm,
    LoreSection,
    NewLocation,
    PublicForm,
    RelationForm,
    RelationSide,
    editor_router,
)
from app.world.knowledge import public_face
from tests.conftest import REPOSITORY


WORLD = "mondo-senza-nome"


@pytest.fixture
def endpoints(project):
    router = editor_router(project)
    return {
        f"{next(iter(route.methods))} {route.path.removeprefix('/api/editor/worlds')}": route.endpoint
        for route in router.routes
    }


def lia_link():
    return CardLink(kind="characters", id="lia")


def test_a_world_is_built_step_by_step(endpoints, project):
    editor = endpoints["POST "](LoreForm(name="Terra Nuova"))
    assert (editor.id, editor.step) == ("terra-nuova", "world")
    assert "no_lore" in {check.key for check in editor.checks}

    editor = endpoints["PUT /{owner}/lore"]("terra-nuova", LoreForm(name="Terra Nuova", intro="Un mondo di isole."))
    assert editor.step == "locations"
    editor = endpoints["POST /{owner}/locations"]("terra-nuova", NewLocation(name="Isola", description="Rocce."))
    assert [location.id for location in editor.locations] == ["isola"] == [
        location.id for location in endpoints["GET /{owner}"]("terra-nuova").locations
    ]
    with pytest.raises(AppError) as error:
        endpoints["POST /{owner}/locations"]("terra-nuova", NewLocation(name="Isola"))
    assert error.value.status_code == 409
    editor = endpoints["POST /{owner}/locations"]("terra-nuova", NewLocation(
        name="Porto", parent="isola", playable=True, opening="Le barche rientrano.",
    ))
    assert editor.created == "isola/porto"
    assert project.location_opening(CardSource("terra-nuova"), "isola/porto") == "*Le barche rientrano.*"
    assert editor.step == "characters"

    editor = endpoints["POST /{owner}/characters"]("terra-nuova", CharacterForm(name="Mara"))
    assert (editor.created, editor.step) == ("mara", "knowledge")
    editor = endpoints["PUT /{owner}/characters/{character}"]("terra-nuova", "mara", CharacterForm(
        name="Mara", public=PublicForm(fame=[FameForm(place="isola", text="La pescatrice più brava.")]),
    ))
    # A character from elsewhere is complete without a home.
    assert editor.step == "done"
    assert not any(check.severity == "missing" for check in editor.checks if check.id == "mara")
    editor = endpoints["PUT /{owner}/characters/{character}"]("terra-nuova", "mara", CharacterForm(
        name="Mara", public=PublicForm(home="isola/porto", fame=editor.characters[0].form.public.fame),
    ))
    editor = endpoints["PUT /{owner}/characters/{character}"]("terra-nuova", "mara", CharacterForm(
        name="Mara", public=editor.characters[0].form.public,
        relations=[RelationForm(name="Sua madre", bond="madre", text="le manca.")],
    ))
    assert editor.step == "done"


def test_the_card_data_is_written_in_the_front_matter(endpoints, project):
    endpoints["POST /{owner}/locations"](WORLD, NewLocation(name="Locanda", parent="valdombra", playable=True))
    endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", CharacterForm(
        name="Lia", intro="Una guardia.", personality="Severa.", strengths="spada", weakness="si fida troppo", speech="frasi brevi",
        public=PublicForm(home="valdombra/locanda", fame=[
            FameForm(place="valdombra/locanda", text="Beve poco."),
            FameForm(place="valdombra", text="Una guardia onesta."),
            FameForm(everywhere=True, text="Porta una spada antica."),
        ]),
    ))

    card = project.card_path(CardSource(WORLD), "lia").read_text(encoding="utf-8")
    # A new heading is in the interface language: English without settings.
    assert card == (
        "---\nhome: valdombra/locanda\nreputation:\n  - place: valdombra/locanda\n    text: Beve poco.\n"
        "  - place: valdombra\n    text: Una guardia onesta.\n  - place: everywhere\n    text: Porta una spada antica.\n"
        "strengths: spada\nweakness: si fida troppo\nspeech: frasi brevi\n---\n\n# Lia\n\nUna guardia.\n\n## Personality\n\nSevera.\n"
    )
    face = public_face(project, CardSource(WORLD), "lia")
    assert face.home == "valdombra/locanda"
    assert [(entry.place, entry.everywhere, entry.text) for entry in face.fame] == [
        ("valdombra/locanda", False, "Beve poco."), ("valdombra", False, "Una guardia onesta."),
        ("everywhere", True, "Porta una spada antica."),
    ]
    assert "Punti di forza: spada\n\nPunti di debolezza: si fida troppo" in project.card(CardSource(WORLD), "lia", "it")


def test_the_inner_life_is_written_in_the_front_matter(endpoints, project):
    editor = endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", CharacterForm(
        name="Lia", ambition="Diventare capitano.", goals=["Trovare il ladro", "", "Pagare il fabbro"],
        fears="Deludere il padre.", commitments=["Di guardia alla porta fino all'alba"],
    ))

    card = project.card_path(CardSource(WORLD), "lia").read_text(encoding="utf-8")
    assert (
        "ambition: Diventare capitano.\ngoals:\n  - Trovare il ladro\n  - Pagare il fabbro\n"
        "fears: Deludere il padre.\ncommitments:\n  - Di guardia alla porta fino all'alba\n"
    ) in card
    form = next(entry.form for entry in editor.characters if entry.id == "lia")
    assert (form.ambition, form.goals, form.commitments) == (
        "Diventare capitano.", ["Trovare il ladro", "Pagare il fabbro"], ["Di guardia alla porta fino all'alba"],
    )
    checks = {check.key for check in editor.checks if check.id == "lia"}
    assert "no_inner_life" not in checks and "many_goals" not in checks


def test_the_inner_life_is_hinted(endpoints):
    editor = endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", CharacterForm(name="Lia"))
    assert "no_inner_life" in {check.key for check in editor.checks if check.id == "lia"}
    editor = endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", CharacterForm(
        name="Lia", goals=["uno", "due", "tre", "quattro"],
    ))
    checks = {check.key for check in editor.checks if check.id == "lia"}
    assert "many_goals" in checks and "no_inner_life" not in checks


def test_what_is_said_needs_a_place(endpoints):
    with pytest.raises(AppError) as error:
        endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", CharacterForm(
            name="Lia", public=PublicForm(home="valdombra", fame=[FameForm(text="Senza luogo.")]),
        ))
    assert error.value.key == "error.editor.place_required"


def test_a_relation_writes_both_sides(endpoints, project):
    editor = endpoints["POST /{owner}/characters"](WORLD, CharacterForm(name="Berto", relations=[RelationForm(
        target=lia_link(), bond="collega", text="la stima.", reverse=RelationSide(bond="collega", text="lo sopporta."),
    )]))

    lia = project.card_path(CardSource(WORLD), "lia").read_text(encoding="utf-8")
    assert "relations:\n  - character: berto\n    bond: collega\n    feeling: lo sopporta.\n" in lia
    berto = next(view.form for view in editor.characters if view.id == "berto")
    assert berto.relations[0].reverse == RelationSide(bond="collega", text="lo sopporta.")
    lia_form = next(view.form for view in editor.characters if view.id == "lia")
    assert lia_form.relations[0].reverse == RelationSide(bond="collega", text="la stima.")

    endpoints["PUT /{owner}/characters/{character}"](WORLD, "berto", CharacterForm(name="Berto", relations=[
        RelationForm(target=lia_link(), bond="collega", text="la stima.", reverse=RelationSide()),
    ]))
    assert "relations" not in project.card_path(CardSource(WORLD), "lia").read_text(encoding="utf-8")


def test_an_answer_without_a_line_appears_as_a_row_to_fill(endpoints):
    endpoints["POST /{owner}/characters"](WORLD, CharacterForm(name="Berto", relations=[
        RelationForm(target=lia_link(), bond="collega", text="la stima."),
    ]))

    editor = endpoints["GET /{owner}"](WORLD)

    lia = next(view.form for view in editor.characters if view.id == "lia")
    assert lia.relations == [RelationForm(
        target=CardLink(kind="characters", id="berto"), name="Berto", reverse=RelationSide(bond="collega", text="la stima."),
    )]
    assert ("berto", "one_sided") in {(check.id, check.key) for check in editor.checks}
    saved = endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", lia).characters[1].form
    assert not saved.sections


def test_names_and_bonds_can_hold_commas_and_colons(endpoints):
    editor = endpoints["POST /{owner}/characters"](WORLD, CharacterForm(name="Berto, il fabbro", relations=[
        RelationForm(target=lia_link(), bond="collega, amica", text="dice: «è brava»."),
    ]))

    berto = next(view.form for view in editor.characters if view.id == "berto-il-fabbro")
    assert (berto.name, berto.relations[0].bond, berto.relations[0].text) == (
        "Berto, il fabbro", "collega, amica", "dice: «è brava».",
    )


def test_an_unchanged_card_is_written_back_as_it_was(endpoints, project):
    card = project.card_path(CardSource(WORLD), "lia")
    text = (
        "---\nstrengths: \"\"\nweakness: si fida troppo\nrelations:\n  - name: Sua madre\n    bond: madre\n"
        "    feeling: le manca.\nmood: allegra\n---\n\n"
        "# Lia\n\nUna guardia.\n\n## Carattere\n\nSevera.\n\n## Passato\n\nHa servito il conte.\n"
    )
    card.write_text(text, encoding="utf-8")

    lia = next(view.form for view in endpoints["GET /{owner}"](WORLD).characters if view.id == "lia")
    assert (lia.personality, lia.relations[0].name) == ("Severa.", "Sua madre")
    assert lia.sections == [CardSection(title="Passato", text="Ha servito il conte.")]
    endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", lia)

    assert card.read_text(encoding="utf-8") == text


def test_fields_hold_plain_text(endpoints, project):
    path = project.worlds_dir / WORLD / "world.md"
    path.write_text(
        "# Mondo\n\nUn mondo\ndi valli.\n\n## Geografia\n\n- **Valdombra**: una valle.\n- **Colli**: pascoli.\n\n"
        "### Il fiume\n\nScorre a sud.\n",
        encoding="utf-8",
    )

    lore = endpoints["GET /{owner}"](WORLD).lore
    assert lore.intro == "Un mondo di valli."
    geography = next(section for section in lore.sections if section.title == "Geografia")
    assert geography.text == "Valdombra: una valle.\nColli: pascoli.\n\nIl fiume\n\nScorre a sud."

    geography.text += "\n\n# Non un titolo\nMa un elenco"
    endpoints["PUT /{owner}/lore"](WORLD, lore)
    assert path.read_text(encoding="utf-8").startswith(
        "# Mondo\n\nUn mondo di valli.\n\n## Geografia\n\n- Valdombra: una valle.\n- Colli: pascoli.\n\n"
        "Il fiume\n\nScorre a sud.\n\n- Non un titolo\n- Ma un elenco\n"
    )


def test_a_location_no_longer_playable_keeps_its_opening(endpoints, project):
    folder = project.location_dir(CardSource(WORLD)) / "valdombra"
    form = endpoints["GET /{owner}"](WORLD).locations[0].form
    assert form.playable and form.opening

    editor = endpoints["PUT /{owner}/locations/{location:path}"](
        WORLD, "valdombra", form.model_copy(update={"playable": False}),
    )

    assert not (folder / "opening.md").exists() and (folder / "opening.disabled.md").is_file()
    assert editor.locations[0].form == form.model_copy(update={"playable": False})
    assert "valdombra" not in [entry.id for entry in project.locations(CardSource(WORLD)) if entry.selectable]

    editor = endpoints["PUT /{owner}/locations/{location:path}"](WORLD, "valdombra", editor.locations[0].form.model_copy(
        update={"playable": True},
    ))
    assert editor.locations[0].form == form
    assert (folder / "opening.md").is_file() and not (folder / "opening.disabled.md").exists()


def test_only_a_new_world_takes_the_sections_of_the_template(endpoints, project):
    copytree(REPOSITORY / "config" / "templates", project.config_dir / "templates")
    template = endpoints["GET /api/editor/lore-template"]()
    assert [(section.title, section.fixed) for section in template.sections][:1] == [("Geography", True)]
    assert template.intro_hint and all(section.fixed and section.hint for section in template.sections)

    sections = [LoreSection(title="Geografia", text="Colline e boschi."), LoreSection(title="Geography", text="Hills.")]
    endpoints["PUT /{owner}/lore"](WORLD, LoreForm(name="Mondo senza nome", intro="Un mondo.", sections=sections))
    assert project.world_card(CardSource(WORLD)) == (
        "# Mondo senza nome\n\nUn mondo.\n\n## Geografia\n\nColline e boschi.\n\n## Geography\n\nHills."
    )
    # The card's own sections, whatever their language: the template guides only those with its titles.
    lore = endpoints["GET /{owner}"](WORLD).lore
    assert [(section.title, section.fixed, bool(section.hint)) for section in lore.sections] == [
        ("Geografia", False, False), ("Geography", False, True),
    ]


@pytest.mark.parametrize(("name", "status"), [("Lia", 409), ("!!!", 422)])
def test_a_card_needs_a_free_name(endpoints, name, status):
    with pytest.raises(AppError) as error:
        endpoints["POST /{owner}/characters"](WORLD, CharacterForm(name=name))
    assert error.value.status_code == status


def test_a_location_is_created_inside_its_parent(endpoints, project):
    editor = endpoints["POST /{owner}/locations"](WORLD, NewLocation(name="Rocca Serra", parent="valdombra", playable=True))
    assert editor.created == "valdombra/rocca-serra"
    assert project.location_opening(CardSource(WORLD), "valdombra/rocca-serra") == ""
    with pytest.raises(AppError) as error:
        endpoints["POST /{owner}/locations"](WORLD, NewLocation(name="Rocca Serra", parent="valdombra"))
    assert error.value.status_code == 409
    with pytest.raises(AppError):
        endpoints["POST /{owner}/locations"](WORLD, NewLocation(name="Torre", parent="nessuna"))


CAMPAIGN_ROUTE = "/api/editor/campaigns/{owner}"


def test_a_campaign_edits_its_own_copy_of_the_world(endpoints, project, campaign):
    editor = endpoints[f"GET {CAMPAIGN_ROUTE}"](campaign.id)
    assert (editor.campaign, editor.step, editor.campaigns) == (campaign.id, "done", [])
    assert not any(view.in_campaign for view in editor.characters)

    lia = next(view.form for view in editor.characters if view.id == "lia")
    endpoints[f"PUT {CAMPAIGN_ROUTE}/characters/{{character}}"](
        campaign.id, "lia", lia.model_copy(update={"intro": "Ora vive al porto."}),
    )
    endpoints[f"PUT {CAMPAIGN_ROUTE}/lore"](campaign.id, LoreForm(name="Copia", intro="Solo in campagna."))
    editor = endpoints[f"POST {CAMPAIGN_ROUTE}/characters"](campaign.id, CharacterForm(
        name="Berto", relations=[RelationForm(target=lia_link(), bond="collega", reverse=RelationSide(bond="amica"))],
    ))

    assert editor.created == "berto"
    assert [view.id for view in editor.characters if view.in_campaign] == ["berto"]
    assert "Ora vive al porto." in project.card_path(campaign.cards, "lia").read_text(encoding="utf-8")
    assert "character: berto" in project.card_path(campaign.cards, "lia").read_text(encoding="utf-8")
    world_lia = project.card_path(CardSource(WORLD), "lia").read_text(encoding="utf-8")
    assert "Ora vive al porto." not in world_lia and "berto" not in world_lia
    assert not project.card_path(CardSource(WORLD), "berto").exists()
    assert "Solo in campagna." not in project.world_card(CardSource(WORLD))
    assert "Solo in campagna." in project.world_card(campaign.cards)


def test_a_campaign_character_takes_no_id_of_the_world(endpoints, project, campaign):
    (project.cast_dir(campaign.cards) / "lia" / "card.md").unlink()
    (project.cast_dir(campaign.cards) / "lia").rmdir()

    with pytest.raises(AppError) as error:
        endpoints[f"POST {CAMPAIGN_ROUTE}/characters"](campaign.id, CharacterForm(name="Lia"))
    assert error.value.status_code == 409


def test_a_renamed_campaign_character_keeps_the_former_name_as_alias(endpoints, project, campaign):
    lia = next(view.form for view in endpoints[f"GET {CAMPAIGN_ROUTE}"](campaign.id).characters if view.id == "lia")
    endpoints[f"PUT {CAMPAIGN_ROUTE}/characters/{{character}}"](campaign.id, "lia", lia.model_copy(update={"name": "Lia Corvo"}))

    archive = read_aliases(project, WORLD, campaign.id)
    person = next(person for person in archive.people if person.card == lia_link())
    assert [(alias.name, alias.status, alias.origin) for alias in person.names] == [("Lia", "approved", "manual")]
    people = campaign_people(project, campaign.cards, archive)
    assert next(view for view in people if view.card == lia_link()).aliases == ["Lia Corvo", "Lia"]


def test_a_renamed_world_character_gets_no_alias(endpoints, project, campaign):
    lia = next(view.form for view in endpoints["GET /{owner}"](WORLD).characters if view.id == "lia")
    endpoints["PUT /{owner}/characters/{character}"](WORLD, "lia", lia.model_copy(update={"name": "Lia Corvo"}))

    assert read_aliases(project, WORLD, campaign.id).people == []


def test_a_campaign_card_keeps_how_the_character_is_now_and_its_history(endpoints, project, campaign):
    lia = next(view.form for view in endpoints[f"GET {CAMPAIGN_ROUTE}"](campaign.id).characters if view.id == "lia")
    editor = endpoints[f"PUT {CAMPAIGN_ROUTE}/characters/{{character}}"](campaign.id, "lia", lia.model_copy(update={
        "mood": "inquieta", "pending": ["Milo mi ha chiesto del sigillo"], "tensions": [""],
    }))

    data = project.card_data(campaign.cards, "lia")
    assert (data.mood, data.pending, data.tensions) == ("inquieta", ["Milo mi ha chiesto del sigillo"], [])
    change, = read_archive(project, campaign.cards, "lia").card_history
    assert (change.origin, set(change.fields)) == ("manual", {"mood", "pending"})
    assert "mood" not in change.before
    saved = next(view.form for view in editor.characters if view.id == "lia")
    assert saved.revision != lia.revision


def test_a_save_does_not_overwrite_a_card_changed_since_it_was_read(endpoints, project, campaign):
    lia = next(view.form for view in endpoints[f"GET {CAMPAIGN_ROUTE}"](campaign.id).characters if view.id == "lia")
    save = endpoints[f"PUT {CAMPAIGN_ROUTE}/characters/{{character}}"]
    save(campaign.id, "lia", lia.model_copy(update={"mood": "inquieta"}))

    with pytest.raises(AppError) as error:
        save(campaign.id, "lia", lia.model_copy(update={"intro": "Ora vive al porto."}))
    assert error.value.status_code == 409
    assert project.card_data(campaign.cards, "lia").mood == "inquieta"
