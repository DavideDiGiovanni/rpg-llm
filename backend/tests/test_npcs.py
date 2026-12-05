from datetime import UTC, datetime
from shutil import copytree

import pytest

from app.core.models import CardSource
from app.i18n import AppError
from app.llm.provider import Settings
from app.world.aliases import AliasName, CardLink, Person, read_aliases, save_aliases
from app.world.editor import CharacterForm, RelationForm
from app.world.npcs import NpcCreation, NpcSubject, create_npc, draft_npc, npc_candidates, npcs_router
from app.world.state import WorldEvidence, WorldFact, read_scene_world, save_world
from tests.conftest import REPOSITORY, JsonProvider


TURNS = [
    ("Entro nella locanda.", "Lia pulisce il bancone."),
    ("Chiamo la cameriera.", "*La figlia del locandiere arriva con la brocca.*"),
    ("Come ti chiami?", "«Marta, messere.»"),
    ("Le lascio un biglietto.", "*Marta sale le scale e chiude la porta.*"),
    ("Torno da Lia.", "Lia ti versa da bere."),
]
# The scene opens with the narrator's opening, so the turns start at message index 1.
OPENING = 1
def sheet(home=None, area="unknown"):
    return {
        "name": "Marta", "intro": "Figlia del locandiere, giovane cameriera della locanda.", "appearance": "",
        "personality": "Timida.", "strengths": "", "weakness": "arrossisce.", "speech": "",
        "ambition": "aprire una locanda tutta sua.", "goals": ["imparare a tenere i conti", ""], "fears": "il buio.",
        "commitments": [], "home": home,
        "fame": [{"area": area, "text": "Serve ai tavoli."}, {"area": "everywhere", "text": "Canta bene."}],
        "relations": [{"name": "Lia", "bond": "amica", "feeling": "la ammira."}],
    }


def add_fact(project, scene, subject, *, session=None, status="approved"):
    with_evidence = WorldEvidence(session=session or scene.id, message_number=OPENING + 8, quote="sale le scale")
    world = read_scene_world(project, scene)
    world.facts.append(WorldFact(
        id=f"fact-{subject.lower()}-{len(world.facts)}", kind="character", subject=subject,
        text=f"{subject} si è ritirata al piano di sopra.", evidence=with_evidence, origin="model", status=status,
        created_at=datetime.now(UTC),
    ))
    save_world(project, scene.cards, world)


def draft_reply(entrance_number=OPENING + 2, exit_quote="Marta sale le scale"):
    return {
        "sheet": sheet(),
        "aliases": ["la figlia del locandiere", "Marta"],
        "entrance": {"number": entrance_number, "quote": "La figlia del locandiere arriva"},
        "exit": {"number": OPENING + 8, "quote": exit_quote},
    }


@pytest.fixture
def scene(project, make_scene):
    copytree(REPOSITORY / "config" / "templates", project.config_dir / "templates")
    scene = make_scene(TURNS)
    add_fact(project, scene, "Marta")
    return scene


def test_candidates_are_world_characters_of_the_scene_without_a_card(project, scene, make_scene):
    add_fact(project, scene, "Lia")
    add_fact(project, scene, "Berto", status="pending")
    add_fact(project, scene, "Nora", session="altra-scena")
    assert [candidate.subject for candidate in npc_candidates(project, scene)] == ["Marta"]


def test_an_extra_is_not_proposed_again(project, scene):
    router = npcs_router(project, lambda: Settings.read(project.settings_path), lambda _profile: None)
    dismiss = next(route.endpoint for route in router.routes if route.path == router.prefix + "/dismiss")
    dismiss(scene.id, NpcSubject(subject="marta"))
    assert npc_candidates(project, scene) == []
    people = read_aliases(project, scene.world, scene.campaign).people
    assert [(person.card, [name.name for name in person.names]) for person in people] == [(None, ["Marta"])]


def test_a_discarded_character_is_not_proposed_again_nor_kept(project, scene):
    router = npcs_router(project, lambda: Settings.read(project.settings_path), lambda _profile: None)
    discard = next(route.endpoint for route in router.routes if route.path == router.prefix + "/discard")
    discard(scene.id, NpcSubject(subject="Marta"))
    assert npc_candidates(project, scene) == []
    assert read_aliases(project, scene.world, scene.campaign).people == []


def test_a_pending_name_of_a_character_with_a_card_is_not_a_candidate(project, scene):
    archive = read_aliases(project, scene.world, scene.campaign)
    archive.people.append(Person(id="characters-lia", card=CardLink(id="lia"), names=[AliasName(
        id="marta", name="Marta", status="pending", origin="model", created_at=datetime.now(UTC),
    )]))
    save_aliases(project, scene.world, scene.campaign, archive)
    assert npc_candidates(project, scene) == []


def test_the_draft_finds_where_the_character_enters_and_leaves(project, scene):
    provider = JsonProvider(draft_reply())
    provider.reply["sheet"]["fame"].append({"area": scene.location, "text": "Porta il vino."})
    game = Settings.read(project.settings_path).game
    draft = draft_npc(project, scene, "Marta", game, lambda _profile: provider, language="it")
    assert (draft.form.name, draft.form.personality, draft.form.weakness) == ("Marta", "Timida.", "arrossisce.")
    assert (draft.form.ambition, draft.form.goals, draft.form.fears) == (
        "aprire una locanda tutta sua.", ["imparare a tenere i conti"], "il buio.",
    )
    # Without a home the NPC lives in the scene's location; an area the world does not have is left out.
    assert draft.form.public.home == scene.location
    assert [(entry.place, entry.everywhere, entry.text) for entry in draft.form.public.fame] == [
        (None, True, "Canta bene."), (scene.location, False, "Porta il vino."),
    ]
    assert draft.form.relations[0].target.id == "lia"
    assert draft.aliases == ["la figlia del locandiere"]
    # The quote is found in the narrator reply after the wrongly numbered player message.
    assert (draft.start, draft.exit) == (OPENING + 3, OPENING + 7)
    request = provider.requests[0]
    assert request["subject"] == "Marta" and scene.location in [location["id"] for location in request["world_locations"]]
    assert request["world"].startswith("# Mondo senza nome") and "Lia" in request["existing_names"]
    schema = provider.schemas[0]["$defs"]
    assert scene.location in schema["DraftSheet"]["properties"]["home"]["anyOf"][0]["enum"]
    assert schema["DraftFame"]["properties"]["area"]["enum"][-1] == "everywhere"
    assert [message["message_number"] for message in request["transcript"]] == list(range(1, len(scene.messages) + 1))


def test_a_quote_not_found_falls_back_to_the_first_message_and_no_exit(project, scene):
    provider = JsonProvider(draft_reply(exit_quote="Marta vola via"))
    provider.reply["entrance"]["quote"] = "Non è mai successo"
    game = Settings.read(project.settings_path).game
    draft = draft_npc(project, scene, "Marta", game, lambda _profile: provider, language="it")
    assert (draft.start, draft.exit) == (0, None)


def test_creating_the_npc_links_its_names_and_brings_it_into_the_scene(project, scene):
    aliases = read_aliases(project, scene.world, scene.campaign)
    aliases.people.append(Person(id="senza-scheda", names=[AliasName(
        id="a1", name="Marta", status="approved", origin="model", created_at=datetime.now(UTC),
    )]))
    save_aliases(project, scene.world, scene.campaign, aliases)
    form = CharacterForm(name="Marta", intro="Figlia del locandiere.", relations=[
        RelationForm(target=CardLink(kind="characters", id="lia"), bond="amica", text="la ammira."),
    ])
    created = create_npc(project, scene, NpcCreation(
        subject="Marta", form=form, aliases=["la figlia del locandiere"], start=OPENING + 3, exit=OPENING + 7,
        expected_message_count=len(scene.messages),
    ))
    assert created.character == "marta"
    assert project.card_path(scene.cards, "marta").read_text(encoding="utf-8") == (
        "---\nstrengths: \"\"\nweakness: \"\"\nrelations:\n  - character: lia\n    bond: amica\n"
        "    feeling: la ammira.\n---\n\n"
        "# Marta\n\nFiglia del locandiere.\n"
    )
    assert not project.card_path(CardSource(scene.world), "marta").exists()
    session = project.read(scene.id)
    assert session.characters == ["lia", "viandante", "marta"]
    assert (session.character_starts["marta"], session.character_exits["marta"]) == (OPENING + 3, OPENING + 8)
    person = next(person for person in read_aliases(project, scene.world, scene.campaign).people if person.id == "senza-scheda")
    assert person.card.id == "marta"
    assert [alias.name for alias in person.names] == ["Marta", "la figlia del locandiere"]
    assert npc_candidates(project, session) == []


@pytest.mark.parametrize("start, exit", [(OPENING + 3, OPENING + 2), (OPENING + 5, OPENING + 3), (OPENING + 10, None)])
def test_the_npc_needs_a_valid_entrance_and_exit(project, scene, start, exit):
    request = NpcCreation(
        subject="Marta", form=CharacterForm(name="Marta"), start=start, exit=exit, expected_message_count=len(scene.messages),
    )
    with pytest.raises(AppError):
        create_npc(project, scene, request)
    assert not project.card_path(scene.cards, "marta").exists()
