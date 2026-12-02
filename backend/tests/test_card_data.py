import pytest

from app.core.cards import Card, CardData, Fame, Relation, body_field, parse_card, render_card
from app.core.models import ProjectDataError


def test_a_card_is_written_and_read_back():
    card = Card(
        data=CardData(
            home="valcrest/castello",
            reputation=[Fame(place="everywhere", text="Il re: severo.\n\nGiusto.")],
            relations=[Relation(character="eleonora", bond="moglie, regina", feeling="la ama.")],
        ),
        body="# Aldric\n\nIl re.",
    )

    text = render_card(card)

    assert text == (
        "---\nhome: valcrest/castello\nreputation:\n  - place: everywhere\n    text: |-\n      Il re: severo.\n\n"
        "      Giusto.\nrelations:\n  - character: eleonora\n    bond: moglie, regina\n    feeling: la ama.\n"
        "---\n\n# Aldric\n\nIl re.\n"
    )
    assert parse_card(text, "aldric") == card


def test_a_text_that_needs_quotes_keeps_its_apostrophes():
    card = Card(data=CardData(speech="dice: «sì» all'oste"), body="# Lia")

    assert render_card(card) == '---\nspeech: "dice: «sì» all\'oste"\n---\n\n# Lia\n'
    assert parse_card(render_card(card), "lia") == card


def test_a_card_without_front_matter_has_only_a_body():
    assert parse_card("# Lia\n\nUna guardia.\n", "lia") == Card(body="# Lia\n\nUna guardia.")
    assert render_card(Card(body="# Lia")) == "# Lia\n"


@pytest.mark.parametrize("front", ["home: [", "relations:\n  - bond: amica", "- una lista"])
def test_an_unreadable_front_matter_names_the_card(front):
    with pytest.raises(ProjectDataError) as error:
        parse_card(f"---\n{front}\n---\n\n# Lia", "characters/lia/card.md")
    assert error.value.key == "error.card.invalid_front_matter"


def test_the_body_headings_are_recognized_in_every_language():
    assert [body_field(heading) for heading in ("Aspetto", "appearance", "Carattere", "Personality", "Passato")] == [
        "appearance", "appearance", "personality", "personality", None,
    ]
