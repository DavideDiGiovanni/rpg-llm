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
from app.memories.profiles import (
    ManualProfile,
    ProfileAnalysis,
    ProfileEdit,
    ProfileReview,
    profile_versions,
    profiles_router,
)
from app.memories.routes import memories_router
from app.world.aliases import AliasName, Person, read_aliases, save_aliases
from tests.conftest import JsonProvider


pytestmark = pytest.mark.usefixtures("italian")
def profile_provider(proposals):
    return JsonProvider({"proposals": proposals})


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


NOW = "Lia ha iniziato a segnare il luogo di ritrovamento dei documenti smarriti."
REGARD = "Lia stima Milo Ferri per la cura con cui riordina l'archivio."


def test_proposals_are_validated(project, scene):
    provider = profile_provider([
        {"section": "now", "person": "", "bond": "", "text": NOW, "memories": [1]},
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": REGARD, "memories": [1, 2, 2]},
        {"section": "relationship", "person": "", "bond": "", "text": "Lia non sa chi sia questa persona misteriosa.", "memories": [1]},
        {"section": "relationship", "person": "Berto", "bond": "", "text": "Lia si fida di Berto come di un fratello.", "memories": [9]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert [(version.person, version.status) for version in result.profile] == [
        (None, "pending"), ("Milo Ferri", "pending"),
    ]
    assert result.profile[1].memories == ["m1", "m2"]
    assert result.rejected_proposals == 2
    assert [memory["number"] for memory in provider.requests[0]["memories"]] == [1, 2]


def test_approved_profile_reaches_markdown_and_context(project, scene):
    endpoints = routes(project, profile_provider([
        {"section": "now", "person": "", "bond": "", "text": NOW, "memories": [1]},
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": REGARD, "memories": [2]},
    ]))
    for version in endpoints["POST analyze"](scene.id).profile:
        endpoints["PUT {version_id}"](scene.id, version.id, ProfileReview(status="approved"))
    markdown = (memory_dir(project, scene.cards, scene.character) / "memories.md").read_text()
    assert f"## Chi è ora\n\n{NOW}" in markdown
    assert f"## Cosa pensa di…\n\n### Milo Ferri\n\n{REGARD}" in markdown
    context = memory_context(project, scene, 1024, "it")
    assert NOW in context and REGARD in context and "## Ricordi" in context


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
        endpoints["PATCH {version_id}"](scene.id, version.id, ProfileEdit(text=NOW))
    assert error.value.status_code == 409
    saved, = read_scene_archive(project, scene).profile
    assert (saved.status, saved.text, saved.proposed_text) == (status, REGARD, None)


def test_undoing_an_approval_restores_the_previous_version(project, scene):
    endpoints = routes(project, profile_provider([]))
    endpoints["POST manual"](scene.id, ManualProfile(text="Lia è una guardia scrupolosa e riservata."))
    endpoints["POST manual"](scene.id, ManualProfile(text=NOW))
    state = read_memories(project, scene)
    assert current_profile(read_scene_archive(project, scene))[0].text == NOW
    endpoints["PUT {version_id}"](scene.id, state.profile[-1].id, ProfileReview(status="pending"))
    in_force = current_profile(read_scene_archive(project, scene))
    assert in_force[0].text == "Lia è una guardia scrupolosa e riservata."


def test_profile_needs_approved_memories(project, make_scene):
    empty = make_scene([])
    with pytest.raises(AppError) as error:
        routes(project, profile_provider([]))["POST analyze"](empty.id)
    assert error.value.status_code == 422


def test_unchanged_section_is_rejected(project, scene):
    archive = read_scene_archive(project, scene)
    archive.profile.append(ProfileVersion(
        id="v1", text=NOW, origin="manual", status="approved", created_at=datetime.now(UTC),
    ))
    save_archive(project, scene.cards, scene.character, archive)
    result = routes(project, profile_provider([
        {"section": "now", "person": "", "bond": "", "text": NOW, "memories": [1]},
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
    return ProfileAnalysis.model_validate({"proposals": [
        {"section": "relationship", "person": "Milo Ferri", "bond": bond, "text": text, "memories": [2]},
    ]})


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


def regard_in_force(project, scene, cited):
    archive = read_scene_archive(project, scene)
    archive.profile.append(ProfileVersion(
        id="v1", person="Milo Ferri", text=REGARD, memories=cited, origin="model", status="approved",
        created_at=datetime.now(UTC),
    ))
    save_archive(project, scene.cards, scene.character, archive)


def test_a_proposal_must_cite_a_memory_new_to_the_profile(project, scene):
    regard_in_force(project, scene, ["m1"])
    provider = profile_provider([
        {"section": "relationship", "person": "Milo Ferri", "bond": "", "text": "Lia stima molto Milo Ferri, che l'ha aiutata.",
         "memories": [1]},
        {"section": "now", "person": "", "bond": "", "text": NOW, "memories": [1, 2]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert [memory["new"] for memory in provider.requests[0]["memories"]] == [False, True]
    assert [(version.person, version.status) for version in result.profile] == [
        ("Milo Ferri", "approved"), (None, "pending"),
    ]
    assert result.rejected_proposals == 1


def test_without_new_memories_the_profile_is_not_asked(project, scene):
    regard_in_force(project, scene, ["m1", "m2"])
    provider = profile_provider([{"section": "now", "person": "", "bond": "", "text": NOW, "memories": [1]}])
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
    assert "Scrivi in prima persona" in provider.system_prompts[0]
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


def test_proposing_again_replaces_the_pending_versions_of_the_model(project, scene):
    archive = read_scene_archive(project, scene)
    archive.profile.append(ProfileVersion(
        id="manual", text=REGARD, person="Milo Ferri", origin="manual", created_at=datetime.now(UTC),
    ))
    save_archive(project, scene.cards, scene.character, archive)
    later = "Lia ha cominciato a tenere un registro dei documenti ritrovati."

    def analyze(text, **options):
        provider = profile_provider([{"section": "now", "person": "", "bond": "", "text": text, "memories": [1]}])
        return routes(project, provider)["POST analyze"](scene.id, **options)

    analyze(NOW)
    assert [version.text for version in analyze(later).profile] == [REGARD, NOW, later]

    again = analyze(NOW, again=True)

    assert [(version.origin, version.text) for version in again.profile] == [("manual", REGARD), ("model", NOW)]
