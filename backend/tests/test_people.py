from datetime import UTC, datetime

import pytest

from app.memories.archive import save_archive
from app.memories.models import MemoryArchive, MemoryEntry, MemoryEvidence, ProfileVersion
from app.world.people import card_relations, people_view


CARD = """# {name}

{intro}

## Carattere

Tranquillo.

## Rapporti

{relations}
"""


def write_card(project, campaign, slug, name, relations, intro="Un abitante di Valdombra."):
    folder = project.cast_dir(campaign.world, "characters") / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "character.md").write_text(CARD.format(name=name, intro=intro, relations=relations), encoding="utf-8")


def by_id(view):
    return {person.id: person for person in view.people}


def test_card_relations_read_names_labels_and_texts():
    relations = card_relations(CARD.format(name="Ines", intro="La regina.", relations="\n".join([
        "- Ruggero, il marito: amore consolidato.",
        "- Tobia e Dalia, gli altri figli: affetto protettivo.",
        "- Ada: amicizia sincera.",
        "- Sua madre, sarta della casa reale.",
        "- [Ada](../ada/character.md) e [Viandante](../../giocatori/viandante/player.md), gli ospiti: curiosità.",
    ])))
    assert [(relation.names, relation.label, relation.text) for relation in relations] == [
        (["Ruggero"], "il marito", "amore consolidato."),
        (["Tobia", "Dalia"], "gli altri figli", "affetto protettivo."),
        (["Ada"], "", "amicizia sincera."),
        (["Sua madre"], "sarta della casa reale.", ""),
        (["Ada", "Viandante"], "gli ospiti", "curiosità."),
    ]
    assert [card.model_dump() if card else None for card in relations[-1].cards] == [
        {"kind": "characters", "id": "ada"}, {"kind": "players", "id": "viandante"},
    ]


def test_linked_names_reach_their_card_whatever_the_written_name(project, campaign, make_scene, world):
    write_card(project, campaign, "lia", "Lia", "- [Re Berto](../berto/character.md), il fratello: gli vuole bene.")
    make_scene([("Saluto Lia.", "*Lia osserva il ponte.*")])
    view = people_view(project, campaign)
    relation = next(relation for relation in view.relations if relation.source == "characters-lia")
    assert (relation.target, relation.label) == ("characters-berto", "il fratello")
    assert "Re Berto, il fratello: gli vuole bene." in project.card(campaign.world, "characters", "lia")
    assert "](" not in project.card(campaign.world, "characters", "lia")


@pytest.fixture
def world(project, campaign):
    write_card(project, campaign, "berto", "Berto", "- Lia, la sorella: la protegge.\n- Sua madre, sarta.")
    write_card(project, campaign, "bruno", "Bruno", "- Berto, l'amico: si fidano.")
    write_card(project, campaign, "ombra", "Ombra", "- Bruno: lo odia.")


def test_people_enter_the_story_when_met_or_named(project, campaign, make_scene, world):
    make_scene([("Saluto Lia.", "*Lia osserva il ponte.* «Berto tornerà stasera», *dice Lia.*")])
    people = by_id(people_view(project, campaign))
    assert people["players-viandante"].status == "met"
    assert people["characters-lia"].status == "met"
    assert people["characters-berto"].status == "named"
    assert people["characters-bruno"].status == "hidden"
    assert people["characters-berto"].other_relations == ["Sua madre, sarta."]


def test_card_relations_link_people_and_campaign_relations_prevail(project, campaign, make_scene, world):
    scene = make_scene([("Saluto Lia.", "*Lia osserva il ponte.*")])
    write_card(project, campaign, "lia", "Lia", "- Berto, il fratello: gli vuole bene.")
    save_archive(project, scene, MemoryArchive(
        entries=[MemoryEntry(
            id="m1", text="Berto ha mentito a Lia sul carro", source="vissuto in prima persona", session=scene.id,
            message_numbers=[2], status="approved",
            evidence=[MemoryEvidence(message_number=2, quote="Lia osserva il ponte")],
        )],
        profile=[ProfileVersion(
            id="r1", person="Berto", text="Lia non si fida più di Berto.", memories=["m1"], origin="model",
            status="approved", created_at=datetime.now(UTC),
        ), ProfileVersion(
            id="r2", person="il mercante", text="Lia lo trova simpatico.", origin="model",
            status="approved", created_at=datetime.now(UTC),
        )],
    ))
    view = people_view(project, campaign)
    relations = {(relation.source, relation.target): relation for relation in view.relations}
    lia_berto = relations["characters-lia", "characters-berto"]
    assert (lia_berto.origin, lia_berto.label, lia_berto.text) == ("campaign", "il fratello", "Lia non si fida più di Berto.")
    assert lia_berto.memories == ["Berto ha mentito a Lia sul carro"]
    assert relations["characters-berto", "characters-lia"].origin == "card"
    stranger = next(person for person in view.people if person.unlinked)
    assert (stranger.name, stranger.status) == ("il mercante", "named")
    assert relations["characters-lia", stranger.id].text == "Lia lo trova simpatico."
