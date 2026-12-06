from datetime import UTC, datetime

import pytest

from app.i18n import AppError
from app.llm.provider import Settings
from app.memories.archive import (
    current_profile,
    memory_dir,
    memory_markdown,
    read_memories,
    read_scene_archive,
    save_archive,
)
from app.memories.models import MemoryArchive, MemoryEntry, MemoryEvidence, ProfileVersion
from app.memories.narrator import memory_context
from app.memories.now import undo_change
from app.memories.profiles import (
    ManualProfile,
    ProfileAnalysis,
    ProfileEdit,
    ProfileReview,
    profile_versions,
    profiles_router,
    proposable_sections,
)
from app.memories.routes import memories_router
from app.world.aliases import AliasName, Person, read_aliases, save_aliases
from tests.conftest import JsonProvider


pytestmark = pytest.mark.usefixtures("italian")
EMPTY_NOW = {
    "pending": [], "goals": [], "commitments": [], "mood": "", "condition": "", "news": [], "tensions": [], "closed": [],
}


def profile_provider(proposals, now=None):
    return JsonProvider({"now": {**EMPTY_NOW, **(now or {})}, "proposals": proposals})


def approved_memory(scene, number, text):
    return MemoryEntry(
        id=f"m{number}", session=scene.id, message_numbers=[1], status="approved", text=text,
        source="vissuto in prima persona", evidence=[MemoryEvidence(message_number=1, quote="Lia osserva")],
    )


@pytest.fixture
def scene(project, make_scene):
    scene = make_scene([])
    archive = MemoryArchive(entries=[
        approved_memory(scene, 1, "Milo Ferri ha restituito a Lia un lasciapassare smarrito"),
        approved_memory(scene, 2, "Milo Ferri ha aiutato Lia a riordinare l'archivio"),
    ])
    save_archive(project, scene.cards, scene.character, archive)
    return scene


def routes(project, provider):
    settings = Settings.read(project.settings_path)
    router = profiles_router(project, lambda: settings, lambda _profile: provider)
    return {f"{next(iter(route.methods))} {route.path.rsplit('/', 1)[-1]}": route.endpoint for route in router.routes}


REGARD = "Lia stima Milo Ferri per la cura con cui riordina l'archivio."


def test_proposals_are_validated(project, scene):
    provider = profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": REGARD, "memories": [1, 2, 2]},
        {"section": "relationship", "person": "", "bond": "", "text": "Lia non sa chi sia questa persona misteriosa.", "memories": [1]},
        {"section": "relationship", "person": "Berto", "bond": "", "text": "Lia si fida di Berto come di un fratello.", "memories": [9]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert [(version.person, version.status) for version in result.profile] == [("Milo Ferri", "pending")]
    assert result.profile[0].memories == ["m1", "m2"]
    assert result.rejected_proposals == 2
    assert [memory["number"] for memory in provider.requests[0]["memories"]] == [1, 2]


def test_approved_profile_reaches_markdown_and_context(project, scene):
    endpoints = routes(project, profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": REGARD, "memories": [2]},
    ]))
    for version in endpoints["POST analyze"](scene.id).profile:
        endpoints["PUT {version_id}"](scene.id, version.id, ProfileReview(status="approved"))
    markdown = (memory_dir(project, scene.cards, scene.character) / "memories.md").read_text()
    assert f"## Cosa pensa di…\n\n### Milo Ferri\n\n{REGARD}" in markdown
    context = memory_context(project, scene, 1024, "it")
    assert REGARD in context and "## Ricordi" in context


def test_editing_a_pending_profile_keeps_its_evidence_and_requires_approval(project, scene):
    previous = "Lia conosce Milo Ferri da prima del suo arrivo in città."
    corrected = "Lia conosceva già Milo Ferri e apprezza come ha riordinato l'archivio."
    endpoints = routes(project, profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": REGARD, "memories": [1, 2]},
    ]))
    endpoints["POST manual"](scene.id, ManualProfile(person="Milo Ferri", text=previous))
    version = endpoints["POST analyze"](scene.id).profile[-1]
    edit = endpoints["PATCH {version_id}"]

    edit(scene.id, version.id, ProfileEdit(text="Lia conosceva già Milo Ferri prima dell'incontro."))
    result = edit(scene.id, version.id, ProfileEdit(text=corrected))
    proposal = result.profile[-1]
    assert (proposal.id, proposal.person, proposal.memories) == (version.id, version.person, version.memories)
    assert (proposal.status, proposal.origin, proposal.text, proposal.proposed_text) == (
        "pending", "model", corrected, REGARD,
    )
    context = memory_context(project, scene, 1024, "it")
    assert previous in context and corrected not in context

    review = endpoints["PUT {version_id}"]
    with pytest.raises(AppError) as error:
        review(scene.id, version.id, ProfileReview(status="approved", expected_text=REGARD))
    assert error.value.status_code == 409
    review(scene.id, version.id, ProfileReview(status="approved", expected_text=corrected))
    context = memory_context(project, scene, 1024, "it")
    assert corrected in context and previous not in context and REGARD not in context


@pytest.mark.parametrize("status", ["approved", "dismissed"])
def test_editing_a_reviewed_profile_proposal_is_rejected(project, scene, status):
    endpoints = routes(project, profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": REGARD, "memories": [2]},
    ]))
    version, = endpoints["POST analyze"](scene.id).profile
    endpoints["PUT {version_id}"](scene.id, version.id, ProfileReview(status=status))

    with pytest.raises(AppError) as error:
        endpoints["PATCH {version_id}"](scene.id, version.id, ProfileEdit(text="Lia non sa più cosa pensare di Milo Ferri."))
    assert error.value.status_code == 409
    saved, = read_scene_archive(project, scene).profile
    assert (saved.status, saved.text, saved.proposed_text) == (status, REGARD, None)


def test_undoing_an_approval_restores_the_previous_version(project, scene):
    endpoints = routes(project, profile_provider([]))
    endpoints["POST manual"](scene.id, ManualProfile(person="Milo Ferri", text="Lia diffida di Milo Ferri, che non conosce."))
    endpoints["POST manual"](scene.id, ManualProfile(person="Milo Ferri", text=REGARD))
    state = read_memories(project, scene)
    assert current_profile(read_scene_archive(project, scene))[0].text == REGARD
    endpoints["PUT {version_id}"](scene.id, state.profile[-1].id, ProfileReview(status="pending"))
    in_force = current_profile(read_scene_archive(project, scene))
    assert in_force[0].text == "Lia diffida di Milo Ferri, che non conosce."


def test_profile_needs_approved_memories(project, make_scene):
    empty = make_scene([])
    with pytest.raises(AppError) as error:
        routes(project, profile_provider([]))["POST analyze"](empty.id)
    assert error.value.status_code == 422


def test_unchanged_section_is_rejected(project, scene):
    archive = read_scene_archive(project, scene)
    archive.profile.append(ProfileVersion(
        id="v1", person="Milo Ferri", text=REGARD, origin="manual", status="approved", created_at=datetime.now(UTC),
    ))
    save_archive(project, scene.cards, scene.character, archive)
    result = routes(project, profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": REGARD, "memories": [1]},
    ]))["POST analyze"](scene.id)
    assert result.rejected_proposals == 1 and len(result.profile) == 1


def bonded_archive(*bonds):
    """Approved relationships with Milo Ferri saying REGARD, one per bond, citing the first memory."""
    return MemoryArchive(profile=[
        ProfileVersion(
            id=f"v{number}", person="Milo Ferri", text=REGARD, bond=bond, memories=["m1"], origin="model",
            status="approved", created_at=datetime.now(UTC),
        )
        for number, bond in enumerate(bonds, start=1)
    ])


def bond_proposal(bond, text=REGARD):
    return ProfileAnalysis.model_validate({"now": EMPTY_NOW, "proposals": [
        {"section": "relationship", "person": "Milo Ferri", "bond": bond, "text": text, "memories": [2]},
    ]}).proposals


def test_a_relationship_without_a_bond_keeps_the_previous_one():
    archive = bonded_archive("amico", None)
    version, = current_profile(archive)
    assert (version.id, version.bond) == ("v2", "amico")
    assert "### Milo Ferri (amico)\n" in memory_markdown("Lia", [version], [], "it")


@pytest.mark.parametrize(("bond", "accepted"), [("fidanzato", True), ("Amico", False), ("", False)])
def test_a_new_bond_alone_changes_the_relationship(bond, accepted):
    versions, outcomes = profile_versions(bond_proposal(bond), ["m1", "m2"], bonded_archive("amico"))
    assert [outcome["outcome"] for outcome in outcomes] == ["accepted" if accepted else "rejected"]
    if accepted:
        assert (versions[0].bond, versions[0].bond_before) == ("fidanzato", "amico")


def test_the_bond_of_the_card_is_in_force_until_the_campaign_has_one():
    card = {"Milo Ferri": "maestro"}
    archive = bonded_archive(None)
    _versions, outcomes = profile_versions(bond_proposal("maestro"), ["m1", "m2"], archive, card_bonds=card)
    assert outcomes[0]["outcome"] == "rejected"
    versions, _outcomes = profile_versions(bond_proposal("rivale"), ["m1", "m2"], archive, card_bonds=card)
    assert (versions[0].bond, versions[0].bond_before) == ("rivale", "maestro")


def test_editing_a_proposal_can_correct_its_bond(project, scene):
    endpoints = routes(project, profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "amico", "text": REGARD, "memories": [2]},
    ]))
    version, = endpoints["POST analyze"](scene.id).profile
    edit = endpoints["PATCH {version_id}"]
    assert edit(scene.id, version.id, ProfileEdit(text=REGARD, bond="collega")).profile[0].bond == "collega"
    assert edit(scene.id, version.id, ProfileEdit(text=REGARD)).profile[0].bond == "collega"


def test_markdown_endpoint_matches_the_file(project, scene):
    settings = Settings.read(project.settings_path)
    router = memories_router(project, lambda: settings, lambda _profile: None)
    endpoint = next(route.endpoint for route in router.routes if route.path.endswith("/markdown"))
    text = endpoint(scene.id).markdown
    assert text in (memory_dir(project, scene.cards, scene.character) / "memories.md").read_text()
    assert "\nMilo Ferri ha restituito a Lia un lasciapassare smarrito.\n" in text


def regard_in_force(project, scene, read):
    """An approved relationship from the memories read, as an earlier update leaves it."""
    archive = read_scene_archive(project, scene)
    archive.profile.append(ProfileVersion(
        id="v1", person="Milo Ferri", text=REGARD, memories=read, origin="model", status="approved",
        created_at=datetime.now(UTC),
    ))
    archive.profile_read = read
    save_archive(project, scene.cards, scene.character, archive)


def test_a_proposal_must_cite_a_memory_new_to_the_profile(project, scene):
    regard_in_force(project, scene, ["m1"])
    provider = profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": "Lia stima molto Milo Ferri, che l'ha aiutata.",
         "memories": [1]},
        {"section": "relationship", "person": "Berto", "bond": "", "text": "Lia si fida di Berto come di un fratello.",
         "memories": [1, 2]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert [memory["new"] for memory in provider.requests[0]["memories"]] == [False, True]
    assert [(version.person, version.status) for version in result.profile] == [
        ("Milo Ferri", "approved"), ("Berto", "pending"),
    ]
    assert result.rejected_proposals == 1
    assert read_scene_archive(project, scene).profile_read == ["m1", "m2"]


def test_without_new_memories_the_profile_is_not_asked(project, scene):
    regard_in_force(project, scene, ["m1", "m2"])
    provider = profile_provider([], {"mood": "inquieta"})
    result = routes(project, provider)["POST analyze"](scene.id)
    assert provider.requests == []
    assert [version.person for version in result.profile] == ["Milo Ferri"]


@pytest.mark.parametrize("named", ["milo ferri", "il cartografo"])
def test_a_relationship_keeps_the_spelling_of_the_one_in_force(project, scene, named):
    aliases = read_aliases(project, scene.world, scene.campaign)
    aliases.people.append(Person(id="milo", names=[
        AliasName(id=f"a{number}", name=name, status="approved", origin="manual", created_at=datetime.now(UTC))
        for number, name in enumerate(["Milo Ferri", "il cartografo"])
    ]))
    save_aliases(project, scene.world, scene.campaign, aliases)
    regard_in_force(project, scene, ["m1"])
    provider = profile_provider([
        {"section": "relationship", "person": named, "bond": "", "text": "Lia si fida di Milo Ferri e conta sul suo aiuto.",
         "memories": [2]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert [(version.person, version.status) for version in result.profile] == [
        ("Milo Ferri", "approved"), ("Milo Ferri", "pending"),
    ]


def test_the_profile_speaks_in_the_first_person(project, scene):
    settings = Settings.read(project.settings_path)
    provider = profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": "Mi fido di Milo Ferri e conto sul suo aiuto.",
         "memories": [1]},
    ])
    router = profiles_router(project, lambda: settings, lambda _profile: provider)
    analyze = next(route.endpoint for route in router.routes if route.path == router.prefix + "/analyze")
    result = analyze(scene.id)
    assert result.profile[0].voice == "first"
    assert "in prima persona" in provider.system_prompts[0]
    assert "«io» è Lia" in memory_markdown("Lia", result.profile, [], "it")


@pytest.mark.parametrize("named", ["mio padre", "Sua madre", "la mia vicina", "his brother"])
def test_a_person_named_through_the_npc_is_rejected(project, scene, named):
    provider = profile_provider([
        {"section": "relationship", "person": named, "bond": "", "text": "Lia vuole bene a questa persona e si fida di lei.",
         "memories": [1]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert result.profile == [] and result.rejected_proposals == 1


def test_a_name_that_looks_like_a_possessive_is_kept(project, scene):
    provider = profile_provider([
        {"section": "relationship", "person": "Mia Rossi", "bond": "", "text": "Lia si fida di Mia Rossi e la stima.", "memories": [1]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert [version.person for version in result.profile] == ["Mia Rossi"]


def test_the_profile_knows_the_campaign_people_and_approving_gives_a_new_name_its_person(project, scene):
    provider = profile_provider([
        {"section": "relationship", "person": "padre di Lia", "bond": "", "text": "Mi fido di mio padre e conto su di lui.",
         "memories": [1]},
        {"section": "relationship", "person": "viandante", "bond": "", "text": "Lia è curiosa del viandante e lo osserva.",
         "memories": [2]},
    ])
    endpoints = routes(project, provider)
    result = endpoints["POST analyze"](scene.id)
    known = provider.requests[0]["known_people"]
    assert ["Viandante"] in known and not any("Lia" in names for names in known)
    for version in result.profile:
        endpoints["PUT {version_id}"](scene.id, version.id, ProfileReview(status="approved"))
    people = read_aliases(project, scene.world, scene.campaign).people
    placeholders = [person for person in people if person.card is None]
    assert [[alias.name for alias in person.names] for person in placeholders] == [["padre di Lia"]]
    assert all(person.card is not None for person in people if person not in placeholders)


def test_now_is_written_on_the_campaign_card_with_its_history(project, scene):
    provider = profile_provider([], {
        "goals": ["ritrovare il sigillo smarrito"], "mood": "inquieta",
        "commitments": ["consegnare il registro a Milo Ferri il 3 di primavera"],
        "closed": [{"item": "riordinare l'archivio", "outcome": "done"}],
    })
    routes(project, provider)["POST analyze"](scene.id)
    data = project.card_data(scene.cards, "lia")
    assert (data.goals, data.mood) == (["ritrovare il sigillo smarrito"], "inquieta")
    assert provider.requests[0]["now_in_force"]["goals"] == []
    assert "today" in provider.requests[0] and "## Adesso" not in provider.requests[0]["card"]
    change, = read_scene_archive(project, scene).card_history
    assert change.origin == "model" and change.memories == ["m1", "m2"]
    assert set(change.fields) == {"goals", "mood", "commitments"}
    assert change.closed == ["riordinare l'archivio (riuscito)"]
    assert "Obiettivi a breve:\n- ritrovare il sigillo smarrito" in project.card(scene.cards, "lia", "it")


def test_the_latest_change_of_the_card_can_be_undone(project, scene):
    before = project.card_path(scene.cards, "lia").read_text()
    routes(project, profile_provider([], {"mood": "inquieta"}))["POST analyze"](scene.id)
    archive = read_scene_archive(project, scene)
    change, = archive.card_history
    undo_change(project, scene.cards, "lia", archive, change.id)
    assert project.card_path(scene.cards, "lia").read_text() == before
    assert archive.card_history == [] and archive.profile_run.change is None


def test_proposing_again_takes_back_the_last_update(project, scene):
    archive = read_scene_archive(project, scene)
    archive.profile.append(ProfileVersion(
        id="manual", text=REGARD, person="Milo Ferri", origin="manual", created_at=datetime.now(UTC),
    ))
    save_archive(project, scene.cards, scene.character, archive)
    later = "Lia stima Milo Ferri e gli affida l'archivio."

    def analyze(text, mood, **options):
        provider = profile_provider(
            [{"section": "relationship", "person": "Milo Ferri", "bond": "", "text": text, "memories": [1]}],
            {"mood": mood},
        )
        return routes(project, provider)["POST analyze"](scene.id, **options), provider

    analyze(later, "inquieta")
    again, provider = analyze(later, "serena", again=True)

    assert [(version.origin, version.text) for version in again.profile] == [("manual", REGARD), ("model", later)]
    assert all(memory["new"] for memory in provider.requests[0]["memories"])
    assert provider.requests[0]["now_in_force"]["mood"] == ""
    assert project.card_data(scene.cards, "lia").mood == "serena"
    assert len(read_scene_archive(project, scene).card_history) == 1


def lived(scene, number, intensity, session=None):
    entry = approved_memory(scene, number, f"Lia ha vissuto il fatto numero {number}")
    return entry.model_copy(update={"intensity": intensity, "session": session or scene.id})


@pytest.mark.parametrize(("intensities", "sections"), [
    (["light", "strong"], []),
    (["strong", "strong"], ["ambition", "fears", "appearance"]),
    (["indelible"], ["ambition", "fears", "appearance"]),
])
def test_the_card_changes_only_for_strong_new_memories(scene, intensities, sections):
    archive = MemoryArchive(entries=[lived(scene, number, level) for number, level in enumerate(intensities)])
    assert proposable_sections(archive) == sections


def test_a_turn_of_character_needs_indelible_memories_from_two_scenes(scene):
    first = lived(scene, 1, "indelible", session="earlier")
    archive = MemoryArchive(entries=[first, lived(scene, 2, "indelible")], profile_read=[first.id])
    assert "personality" in proposable_sections(archive)
    archive.entries[1] = lived(scene, 2, "indelible", session="earlier")
    assert "personality" not in proposable_sections(archive)


def test_an_approved_change_of_the_card_is_written_there_and_undone(project, scene):
    archive = read_scene_archive(project, scene)
    archive.entries[0] = archive.entries[0].model_copy(update={"intensity": "indelible"})
    save_archive(project, scene.cards, scene.character, archive)
    scar = "Lia ha una cicatrice che le attraversa la guancia sinistra."
    provider = profile_provider([
        {"section": "appearance", "person": "", "bond": "", "text": scar, "memories": [1]},
        {"section": "personality", "person": "", "bond": "", "text": "Lia non si fida più di nessuno.", "memories": [1]},
    ])
    endpoints = routes(project, provider)
    result = endpoints["POST analyze"](scene.id)
    assert provider.requests[0]["may_propose"] == ["relationship", "ambition", "fears", "appearance"]
    assert provider.requests[0]["card_sections"]["appearance"] == ""
    version, = result.profile
    assert (version.section, version.person, version.text_before) == ("appearance", None, "")
    assert result.rejected_proposals == 1
    before = project.card_path(scene.cards, "lia").read_text()

    endpoints["PUT {version_id}"](scene.id, version.id, ProfileReview(status="approved"))
    assert f"## Aspetto\n\n{scar}" in project.card_path(scene.cards, "lia").read_text()
    assert current_profile(read_scene_archive(project, scene)) == []

    endpoints["PUT {version_id}"](scene.id, version.id, ProfileReview(status="pending"))
    assert project.card_path(scene.cards, "lia").read_text() == before
