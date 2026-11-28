import json

import pytest
from fastapi import HTTPException

import app.memories as memories
from app.provider import ChatResult, Settings
from app.rewrites import rewrites_router


class RewriteProvider:
    def __init__(self, rewrites):
        self.rewrites = rewrites
        self.requests = []

    def structured_chat(self, messages, schema):
        self.requests.append(json.loads(messages[1]["content"]))
        return ChatResult(content=json.dumps({"riscritture": self.rewrites}), done_reason="stop")


@pytest.fixture
def scene(project, make_scene):
    scene = make_scene([("«Sono Milo Ferri, un cartografo inviato dal consiglio.»",
                         "*Lia controlla l'incarico.* «Ti aspettavo, Milo.» *dice Lia.*")])
    archive = memories.MemoryArchive(entries=[
        memories.MemoryEntry(
            id="m1", session=scene.id, message_numbers=[3], status="approved", source="Lia (messaggio 3)",
            text="Ha dichiarato di essere il cartografo mandato dal consiglio",
            evidence=[memories.MemoryEvidence(message_number=3, quote="Ti aspettavo, Milo.")],
        ),
        memories.MemoryEntry(
            id="m2", session=scene.id, message_numbers=[3], status="approved", source="vissuto in prima persona",
            text="Lia ha verificato l'incarico di Milo Ferri",
            evidence=[memories.MemoryEvidence(message_number=3, quote="Lia controlla l'incarico")],
        ),
    ])
    memories.save_archive(project, scene, archive)
    return scene


def routes(project, provider):
    settings = Settings.read(project.settings_path)
    router = rewrites_router(project, lambda: settings, lambda _profile: provider)
    return {next(iter(route.methods)): route.endpoint for route in router.routes}


CLEAR = "Milo Ferri ha dichiarato di essere un cartografo inviato dal consiglio"


def test_rewrites_are_proposed_with_context(project, scene):
    provider = RewriteProvider([
        {"numero": 1, "testo": CLEAR, "fonte": "detto da Milo Ferri"},
        {"numero": 2, "testo": "Lia ha verificato l'incarico di Milo Ferri", "fonte": "vissuto in prima persona"},
        {"numero": 7, "testo": "Un ricordo che non esiste affatto", "fonte": "vissuto in prima persona"},
    ])
    state = routes(project, provider)["POST"](scene.id)
    request = provider.requests[0]["ricordi"][0]
    assert request["messaggio_del_giocatore"].startswith("«Sono Milo Ferri")
    assert [entry.rewrite.text if entry.rewrite else None for entry in state.entries] == [CLEAR, None]
    assert state.rejected_proposals == 2


def test_approved_rewrite_replaces_the_text(project, scene):
    endpoints = routes(project, RewriteProvider([{"numero": 1, "testo": CLEAR, "fonte": "detto da Milo Ferri"}]))
    endpoints["POST"](scene.id)
    state = endpoints["PUT"](scene.id, "m1", memories.MemoryReview(status="approved"))
    entry = state.entries[0]
    assert (entry.text, entry.source, entry.rewrite) == (CLEAR, "detto da Milo Ferri", None)
    assert entry.proposed_text == "Ha dichiarato di essere il cartografo mandato dal consiglio"
    assert f"\n{CLEAR}.\n" in (memories.memory_dir(project, scene) / "memorie.md").read_text()


def test_dismissed_rewrite_keeps_the_text(project, scene):
    endpoints = routes(project, RewriteProvider([{"numero": 1, "testo": CLEAR, "fonte": "detto da Milo Ferri"}]))
    endpoints["POST"](scene.id)
    state = endpoints["PUT"](scene.id, "m1", memories.MemoryReview(status="dismissed"))
    assert (state.entries[0].text, state.entries[0].rewrite) == (
        "Ha dichiarato di essere il cartografo mandato dal consiglio", None,
    )
    with pytest.raises(HTTPException):
        endpoints["PUT"](scene.id, "m1", memories.MemoryReview(status="approved"))


def test_analysis_instructions_ask_for_explicit_subjects():
    assert "soggetto esplicito" in memories.ANALYSIS_INSTRUCTIONS
