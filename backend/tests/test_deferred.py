import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from time import monotonic

import pytest

from app.campaign import deferred
from app.campaign.deferred import AnalysisWorker, queue_path, read_queue
from app.campaign.routes import EndSceneProgress
from app.i18n import AppError
from app.llm.provider import BACKGROUND, ModelGate, Settings
from app.main import create_app
from app.memories.archive import read_scene_archive, save_archive
from app.memories.models import ProfileVersion
from tests.conftest import all_routes


@pytest.fixture
def calls(monkeypatch):
    """The analyses the worker runs, in order, instead of asking a model."""
    done = []
    monkeypatch.setattr(deferred, "analyze_scene_memories",
                        lambda _project, scene, *_args, character, **_kw: done.append(("memories", scene, character)))
    monkeypatch.setattr(deferred, "reorganize_memories",
                        lambda _project, _settings, _factory, scene, character, automatic: done.append(
                            ("reorganize", scene, character, automatic)))
    monkeypatch.setattr(deferred, "update_profile",
                        lambda _project, _settings, _factory, session, character: done.append(
                            ("profile", session.id, character)))
    monkeypatch.setattr(deferred, "analyze_scene_world", lambda _project, scene, *_args, **_kw: done.append(("world", scene)))
    return done


@pytest.fixture
def worker(project, monkeypatch):
    settings = Settings.read(project.settings_path)
    made = AnalysisWorker(project, lambda: settings, lambda _profile: None)
    # The tests run the queue themselves, one scene at a time.
    monkeypatch.setattr(made, "start", lambda: None)
    return made


def run_once(worker, campaign):
    worker.analyze(campaign, worker.next_item(campaign))


def test_the_player_calls_go_before_the_queued_ones():
    gate = ModelGate(quiet=0)
    order = []
    holding = threading.Event()
    release = threading.Event()

    def call(name, background, ready=None):
        BACKGROUND.set(background)
        if ready:
            ready.set()
        with gate.call():
            order.append(name)
            if name == "first":
                holding.set()
                release.wait()

    first = threading.Thread(target=call, args=("first", False))
    first.start()
    holding.wait()
    queued_ready, player_ready = threading.Event(), threading.Event()
    queued = threading.Thread(target=call, args=("queued", True, queued_ready))
    queued.start()
    queued_ready.wait()
    player = threading.Thread(target=call, args=("player", False, player_ready))
    player.start()
    player_ready.wait()
    while gate.waiting == 0:
        threading.Event().wait(0.01)
    release.set()
    for thread in (first, queued, player):
        thread.join(5)
    assert order == ["first", "player", "queued"]


def test_a_queued_call_waits_for_the_player_to_be_quiet():
    gate = ModelGate(quiet=0.3)

    def timed(background):
        BACKGROUND.set(background)
        with gate.call():
            return monotonic()

    with ThreadPoolExecutor() as pool:
        started = monotonic()
        assert pool.submit(timed, True).result() - started < 0.2
        player_done = pool.submit(timed, False).result()
        queued = pool.submit(timed, True).result()
    assert queued - player_done >= 0.3


def test_save_and_continue_queues_the_closed_scene(project, campaign, make_scene, monkeypatch):
    queued = []
    monkeypatch.setattr(AnalysisWorker, "enqueue", lambda _self, queued_campaign, scene, *, first: queued.append(
        (queued_campaign.id, scene, first)))
    scene = make_scene([])
    app = create_app(project.root, lambda _profile: None)
    end = next(route.endpoint for route in all_routes(app) if getattr(route, "path", "") == "/api/sessions/{session_id}/end")

    end(scene.id, EndSceneProgress(kind="stesso_giorno", moment="sera", defer_analysis=True))

    assert queued == [(campaign.id, scene.id, [])]
    assert project.read(scene.id).closed


def test_the_queue_analyzes_and_updates_each_character_then_the_world(project, campaign, make_scene, worker, calls):
    scene = make_scene([])
    worker.enqueue(campaign, scene.id)
    assert worker.status(campaign)[0].done == 0

    run_once(worker, campaign)

    characters = project.read(scene.id).characters
    assert calls == [
        *[step for character in characters
          for step in (("memories", scene.id, character), ("reorganize", scene.id, character, True),
                       ("profile", scene.id, character))],
        ("world", scene.id),
    ]
    assert read_queue(project, campaign).scenes[0].done
    # Analyzed, with no proposal left to review: the page no longer shows it.
    assert worker.status(campaign) == [] and not queue_path(project, campaign).exists()
    assert worker.next_item(campaign) is None


def test_a_stopped_analysis_waits_for_try_again(project, campaign, make_scene, worker, calls, monkeypatch):
    scene = make_scene([])
    worker.enqueue(campaign, scene.id)

    def unreachable(*_args, **_kw):
        raise AppError("error.reorganize.running")

    monkeypatch.setattr(deferred, "analyze_scene_world", unreachable)
    run_once(worker, campaign)
    status, = worker.status(campaign)
    assert status.error and not status.finished and worker.next_item(campaign) is None

    monkeypatch.setattr(deferred, "analyze_scene_world", lambda *_args, **_kw: calls.append(("world", scene.id)))
    worker.retry(campaign)
    run_once(worker, campaign)
    assert calls[-1] == ("world", scene.id) and worker.status(campaign) == []


def test_the_queue_resumes_after_a_restart(project, campaign, make_scene, worker, monkeypatch):
    scene = make_scene([])
    worker.enqueue(campaign, scene.id)
    started = []
    restarted = AnalysisWorker(project, worker.read_settings, worker.provider_factory)
    monkeypatch.setattr(restarted, "start", lambda: started.append(True))

    restarted.resume()

    assert started == [True] and restarted.next_item(campaign).scene == scene.id


def test_a_queued_scene_stays_while_a_profile_proposal_waits(project, campaign, make_scene, worker, calls):
    scene = make_scene([])
    character = project.read(scene.id).characters[0]
    archive = read_scene_archive(project, scene, character)
    archive.profile.append(ProfileVersion(
        id="v", person="Milo", text="Milo mi deve ancora un favore.", origin="model", created_at=datetime.now(UTC),
    ))
    save_archive(project, scene.cards, character, archive)
    worker.enqueue(campaign, scene.id)
    run_once(worker, campaign)
    assert [item.finished for item in worker.status(campaign)] == [True]

    archive.profile[0].status = "dismissed"
    save_archive(project, scene.cards, character, archive)
    assert worker.status(campaign) == []


def test_the_characters_of_the_next_scene_are_analyzed_first(project, campaign, make_scene, worker, calls):
    scene = make_scene([])
    characters = project.read(scene.id).characters
    worker.enqueue(campaign, scene.id, first=[characters[-1]])
    run_once(worker, campaign)
    analyzed = [call[2] for call in calls if call[0] == "memories"]
    assert analyzed == [characters[-1], *characters[:-1]]


def test_ollama_going_off_stops_the_queue_with_a_readable_error_and_try_again_resumes(
    project, campaign, make_scene, monkeypatch,
):
    from app.llm.provider import ProviderError
    from tests.conftest import JsonProvider

    scene = make_scene([("Saluto Lia.", "*Lia osserva il ponte.* «Hai visto Berto?» *chiede Lia.*")])
    online = []
    settings = Settings.read(project.settings_path)

    def provider_factory(_profile):
        if not online:
            raise ProviderError("error.ollama.unreachable", url="http://127.0.0.1:11434/")
        return JsonProvider({"memories": []})

    made = AnalysisWorker(project, lambda: settings, provider_factory)
    monkeypatch.setattr(made, "start", lambda: None)
    for name in ("reorganize_memories", "update_profile", "analyze_scene_world"):
        monkeypatch.setattr(deferred, name, lambda *_args, **_kw: None)
    made.enqueue(campaign, scene.id)

    run_once(made, campaign)
    status, = made.status(campaign)
    assert "127.0.0.1:11434" in status.error and not status.finished and status.done == 0
    assert made.next_item(campaign) is None

    online.append(True)
    made.retry(campaign)
    run_once(made, campaign)
    assert read_queue(project, campaign).scenes[0].done
    assert read_scene_archive(project, project.read(scene.id), scene.character).analyzed[scene.id] == len(
        project.read(scene.id).messages,
    )
