import json
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

import app.memories as memories
from app.profiles import ManualProfile, profiles_router
from app.provider import ChatResult, Settings


class ProfileProvider:
    def __init__(self, proposals):
        self.proposals = proposals
        self.requests = []

    def structured_chat(self, messages, schema):
        self.requests.append(json.loads(messages[1]["content"]))
        return ChatResult(content=json.dumps({"proposte": self.proposals}), done_reason="stop")


def approved_memory(scene, number, text):
    return memories.MemoryEntry(
        id=f"m{number}", session=scene.id, message_numbers=[1], status="approved", text=text,
        source="vissuto in prima persona", evidence=[memories.MemoryEvidence(message_number=1, quote="Lia osserva")],
    )


@pytest.fixture
def scene(project, make_scene):
    scene = make_scene([])
    archive = memories.MemoryArchive(entries=[
        approved_memory(scene, 1, "Milo Ferri ha restituito a Lia un lasciapassare smarrito"),
        approved_memory(scene, 2, "Milo Ferri ha aiutato Lia a riordinare l'archivio"),
    ])
    memories.save_archive(project, scene, archive)
    return scene


def routes(project, provider):
    settings = Settings.read(project.settings_path)
    router = profiles_router(project, lambda: settings, lambda _profile: provider)
    return {f"{next(iter(route.methods))} {route.path.rsplit('/', 1)[-1]}": route.endpoint for route in router.routes}


NOW = "Lia ha iniziato a segnare il luogo di ritrovamento dei documenti smarriti."
REGARD = "Lia stima Milo Ferri per la cura con cui riordina l'archivio."


def test_proposals_are_validated(project, scene):
    provider = ProfileProvider([
        {"sezione": "chi_e_ora", "persona": "", "testo": NOW, "ricordi": [1]},
        {"sezione": "rapporto", "persona": "Milo Ferri", "testo": REGARD, "ricordi": [1, 2, 2]},
        {"sezione": "rapporto", "persona": "", "testo": "Lia non sa chi sia questa persona misteriosa.", "ricordi": [1]},
        {"sezione": "rapporto", "persona": "Berto", "testo": "Lia si fida di Berto come di un fratello.", "ricordi": [9]},
    ])
    result = routes(project, provider)["POST analyze"](scene.id)
    assert [(version.person, version.status) for version in result.profile] == [
        (None, "pending"), ("Milo Ferri", "pending"),
    ]
    assert result.profile[1].memories == ["m1", "m2"]
    assert result.rejected_proposals == 2
    assert [memory["numero"] for memory in provider.requests[0]["ricordi"]] == [1, 2]


def test_approved_profile_reaches_markdown_and_context(project, scene):
    endpoints = routes(project, ProfileProvider([
        {"sezione": "chi_e_ora", "persona": "", "testo": NOW, "ricordi": [1]},
        {"sezione": "rapporto", "persona": "Milo Ferri", "testo": REGARD, "ricordi": [2]},
    ]))
    for version in endpoints["POST analyze"](scene.id).profile:
        endpoints["PUT {version_id}"](scene.id, version.id, memories.MemoryReview(status="approved"))
    markdown = (memories.memory_dir(project, scene) / "memorie.md").read_text()
    assert f"## Chi è ora\n\n{NOW}" in markdown
    assert f"## Cosa pensa di…\n\n### Milo Ferri\n\n{REGARD}" in markdown
    context = memories.memory_context(project, scene, 1024)
    assert NOW in context and REGARD in context and "## Ricordi" in context


def test_undoing_an_approval_restores_the_previous_version(project, scene):
    endpoints = routes(project, ProfileProvider([]))
    endpoints["POST manual"](scene.id, ManualProfile(text="Lia è una guardia scrupolosa e riservata."))
    endpoints["POST manual"](scene.id, ManualProfile(text=NOW))
    state = memories.read_memories(project, scene)
    assert memories.current_profile(memories.read_archive(project, scene))[0].text == NOW
    endpoints["PUT {version_id}"](scene.id, state.profile[-1].id, memories.MemoryReview(status="pending"))
    in_force = memories.current_profile(memories.read_archive(project, scene))
    assert in_force[0].text == "Lia è una guardia scrupolosa e riservata."


def test_profile_needs_approved_memories(project, make_scene):
    empty = make_scene([])
    with pytest.raises(HTTPException) as error:
        routes(project, ProfileProvider([]))["POST analyze"](empty.id)
    assert error.value.status_code == 422


def test_unchanged_section_is_rejected(project, scene):
    archive = memories.read_archive(project, scene)
    archive.profile.append(memories.ProfileVersion(
        id="v1", text=NOW, origin="manual", status="approved", created_at=datetime.now(UTC),
    ))
    memories.save_archive(project, scene, archive)
    result = routes(project, ProfileProvider([
        {"sezione": "chi_e_ora", "persona": "", "testo": NOW, "ricordi": [1]},
    ]))["POST analyze"](scene.id)
    assert result.rejected_proposals == 1 and len(result.profile) == 1


def test_markdown_endpoint_matches_the_file(project, scene):
    settings = Settings.read(project.settings_path)
    router = memories.memories_router(project, lambda: settings, lambda _profile: None)
    endpoint = next(route.endpoint for route in router.routes if route.path.endswith("/markdown"))
    text = endpoint(scene.id).markdown
    assert text in (memories.memory_dir(project, scene) / "memorie.md").read_text()
    assert "\nMilo Ferri ha restituito a Lia un lasciapassare smarrito.\n" in text
