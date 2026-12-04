import json

import pytest

from app.core.prompts import prompt_rules
from app.llm.provider import Settings
from app.memories.archive import memory_dir, read_scene_archive, save_archive
from app.memories.models import EntryReview, MemoryArchive, MemoryEntry, MemoryEvidence
from app.memories.prompts import memory_style
from app.memories.reorganize import MergeProposal, ReorganizeAnalysis, apply_proposals
from app.memories.rewrites import rewrites_router
from app.memories.routes import memories_router
from tests.conftest import JsonProvider


def rewrite_provider(rewrites):
    return JsonProvider({"rewrites": rewrites})


@pytest.fixture
def scene(project, make_scene):
    scene = make_scene([("«Sono Milo Ferri, un cartografo inviato dal consiglio.»",
                         "*Lia controlla l'incarico.* «Ti aspettavo, Milo.» *dice Lia.*")])
    archive = MemoryArchive(entries=[
        MemoryEntry(
            id="m1", session=scene.id, message_numbers=[3], status="approved", source="Lia (messaggio 3)",
            text="Ha dichiarato di essere il cartografo mandato dal consiglio",
            evidence=[MemoryEvidence(message_number=3, quote="Ti aspettavo, Milo.")],
        ),
        MemoryEntry(
            id="m2", session=scene.id, message_numbers=[3], status="approved", source="vissuto in prima persona",
            text="Lia ha verificato l'incarico di Milo Ferri",
            evidence=[MemoryEvidence(message_number=3, quote="Lia controlla l'incarico")],
        ),
    ])
    save_archive(project, scene.cards, scene.character, archive)
    return scene


def routes(project, provider):
    """The rewrite proposal, and the review of memories that approves or dismisses it."""
    settings = Settings.read(project.settings_path)
    propose = rewrites_router(project, lambda: settings, lambda _profile: provider).routes[0].endpoint
    review = next(
        route.endpoint for route in memories_router(project, lambda: settings, lambda _profile: None).routes
        if route.path.endswith("/{entry_id}") and "PUT" in route.methods
    )
    return propose, review


CLEAR = "Milo Ferri ha dichiarato di essere un cartografo inviato dal consiglio"
ORIGINAL = "Ha dichiarato di essere il cartografo mandato dal consiglio"


def proposed_rewrite(state):
    return next(entry for entry in state.entries if entry.merged_from == ["m1"])


def test_rewrites_are_proposed_as_merges_with_context(project, scene):
    provider = rewrite_provider([
        {"number": 1, "text": CLEAR, "source": "detto da Milo Ferri"},
        {"number": 2, "text": "Lia ha verificato l'incarico di Milo Ferri", "source": "vissuto in prima persona"},
        {"number": 7, "text": "Un ricordo che non esiste affatto", "source": "vissuto in prima persona"},
    ])
    propose, _review = routes(project, provider)
    state = propose(scene.id)
    assert provider.requests[0]["memories"][0]["previous_message"].startswith("[Viandante] «Sono Milo Ferri")
    rewrite = proposed_rewrite(state)
    assert (rewrite.text, rewrite.status, rewrite.origin) == (CLEAR, "pending", "merge")
    assert rewrite.evidence == state.entries[0].evidence
    assert state.rejected_proposals == 2


def test_approved_rewrite_archives_the_old_wording_until_undone(project, scene):
    propose, review = routes(project, rewrite_provider([{"number": 1, "text": CLEAR, "source": "detto da Milo Ferri"}]))
    rewrite = proposed_rewrite(propose(scene.id))
    state = review(scene.id, rewrite.id, EntryReview(status="approved"))
    assert [(entry.id, entry.status) for entry in state.entries][:1] == [("m1", "archived")]
    markdown = (memory_dir(project, scene.cards, scene.character) / "memories.md").read_text()
    assert f"\n{CLEAR}.\n" in markdown and ORIGINAL not in markdown
    state = review(scene.id, rewrite.id, EntryReview(status="pending"))
    assert state.entries[0].status == "approved"


def test_a_rewrite_of_a_pinned_memory_stays_pinned(project, scene):
    archive = read_scene_archive(project, scene)
    archive.entries[0].pinned = True
    save_archive(project, scene.cards, scene.character, archive)
    propose, review = routes(project, rewrite_provider([{"number": 1, "text": CLEAR, "source": "detto da Milo Ferri"}]))
    rewrite = proposed_rewrite(propose(scene.id))
    state = review(scene.id, rewrite.id, EntryReview(status="approved"))
    assert [entry.pinned for entry in state.entries if entry.id in ("m1", rewrite.id)] == [False, True]
    state = review(scene.id, rewrite.id, EntryReview(status="pending"))
    assert [entry.pinned for entry in state.entries if entry.id in ("m1", rewrite.id)] == [True, False]


def test_examined_memories_are_not_sent_again(project, scene):
    provider = rewrite_provider([])
    propose, _review = routes(project, provider)
    propose(scene.id)
    propose(scene.id)
    assert [len(request["memories"]) for request in provider.requests] == [2]


def test_a_pending_rewrite_of_an_older_archive_becomes_a_merge(project, scene):
    path = memory_dir(project, scene.cards, scene.character) / "memories.json"
    data = json.loads(path.read_text())
    data["entries"][0]["rewrite"] = {"text": CLEAR, "source": "detto da Milo Ferri"}
    path.write_text(json.dumps(data))
    archive = read_scene_archive(project, scene)
    assert [entry.merged_from for entry in archive.entries] == [[], ["m1"], []]
    assert archive.entries[1].text == CLEAR


def test_analysis_instructions_ask_for_explicit_subjects(project):
    assert "soggetto esplicito" in prompt_rules("memory_style", "it")
    assert "explicit subject" in prompt_rules("memory_style", "en")


def test_with_first_person_memories_rewrites_speak_in_the_first_person(project, scene):
    settings = Settings.read(project.settings_path).model_copy(update={"memory_voice": "first"})
    provider = rewrite_provider([{"number": 1, "text": "Milo Ferri mi ha detto di essere un cartografo",
                                  "source": "detto da Milo Ferri"}])
    propose = rewrites_router(project, lambda: settings, lambda _profile: provider).routes[0].endpoint
    rewrite = proposed_rewrite(propose(scene.id))
    assert rewrite.voice == "first"
    assert memory_style(settings.language, "first") in provider.system_prompts[0]


def test_with_first_person_memories_merges_speak_in_the_first_person(scene):
    archive = MemoryArchive()
    candidates = [
        MemoryEntry(id=f"c{number}", session=scene.id, message_numbers=[3], status="approved",
                             text=text, source="vissuto in prima persona", evidence=[])
        for number, text in enumerate(["Milo Ferri mi ha mostrato l'incarico", "Ho verificato l'incarico di Milo"])
    ]
    archive.entries.extend(candidates)
    analysis = ReorganizeAnalysis(archives=[], merges=[MergeProposal(
        numbers=[1, 2], text="Milo Ferri mi ha mostrato l'incarico e l'ho verificato", source="vissuto in prima persona",
    )])
    apply_proposals(analysis, candidates, archive, scene.id, "first")
    merged = next(entry for entry in archive.entries if entry.origin == "merge")
    assert merged.voice == "first" and merged.merged_from == ["c0", "c1"]
