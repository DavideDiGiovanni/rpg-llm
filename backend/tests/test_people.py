from datetime import UTC, datetime

import pytest

from app.core.cards import Card, CardData, Relation, render_card
from app.memories.archive import save_archive
from app.memories.models import MemoryArchive, MemoryEntry, MemoryEvidence, ProfileVersion
from app.world.people import people_view


def write_card(project, campaign, slug, name, relations, intro="Un abitante di Valdombra."):
    folder = project.cast_dir(campaign.cards, "characters") / slug
    folder.mkdir(parents=True, exist_ok=True)
    card = Card(
        data=CardData(relations=[Relation(**relation) for relation in relations]),
        body=f"# {name}\n\n{intro}\n\n## Carattere\n\nTranquillo.",
    )
    (folder / "card.md").write_text(render_card(card), encoding="utf-8")


def by_id(view):
    return {person.id: person for person in view.people}


def test_relations_reach_their_card_by_id(project, campaign, make_scene, world):
    write_card(project, campaign, "lia", "Lia", [{"character": "berto", "bond": "il fratello", "feeling": "gli vuole bene."}])
    make_scene([("Saluto Lia.", "*Lia osserva il ponte.*")])
    view = people_view(project, campaign)
    relation = next(relation for relation in view.relations if relation.source == "characters-lia")
    assert (relation.target, relation.label) == ("characters-berto", "il fratello")
    card = project.card(campaign.cards, "characters", "lia", "it")
    assert card.endswith("## Carattere\n\nTranquillo.\n\n## Rapporti\n\n- Berto, il fratello: gli vuole bene.")


@pytest.fixture
def world(project, campaign):
    write_card(project, campaign, "berto", "Berto", [
        {"character": "lia", "bond": "la sorella", "feeling": "la protegge."}, {"name": "Sua madre", "bond": "sarta."},
    ])
    # A name without a card reaches the person with that name in the campaign.
    write_card(project, campaign, "bruno", "Bruno", [{"name": "Berto", "bond": "l'amico", "feeling": "si fidano."}])
    write_card(project, campaign, "ombra", "Ombra", [{"character": "bruno", "feeling": "lo odia."}])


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
    write_card(project, campaign, "lia", "Lia", [{"character": "berto", "bond": "il fratello", "feeling": "gli vuole bene."}])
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
            id="r2", person="il mercante", text="Lia lo trova simpatico.", bond="amico", origin="model",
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
    assert (relations["characters-lia", stranger.id].label, relations["characters-lia", stranger.id].text) == (
        "amico", "Lia lo trova simpatico.",
    )
