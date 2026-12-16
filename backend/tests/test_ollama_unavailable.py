"""What the player sees when Ollama is off or lacks the chosen model, against a small fake Ollama server."""
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from app.i18n import AppError
from app.llm.ollama_catalog import CatalogError, list_ollama_models
from app.llm.provider import ProviderError, Settings, create_provider
from app.llm.settings_api import SettingsSnapshot, settings_router
from app.memories.archive import read_scene_archive
from app.memories.models import MemoryArchive
from app.memories.routes import memories_router


MISSING = "gemma4:12b"


class FakeOllama(BaseHTTPRequestHandler):
    def do_GET(self):
        self.reply(200, {"models": [{"name": "ministral:latest"}]})

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.reply(404, {"error": f"model '{MISSING}' not found"})

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        pass


@pytest.fixture
def ollama_on():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def ollama_off():
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{free.getsockname()[1]}"


def use_ollama(project, address, model=MISSING):
    data = json.loads(project.settings_path.read_text(encoding="utf-8"))
    for role in ("game", "memory"):
        data[role].update(base_url=address, model=model)
    project.settings_path.write_text(json.dumps(data), encoding="utf-8")


def analyze(project, scene):
    endpoints = {
        route.path: route.endpoint for route in memories_router(
            project, lambda: Settings.read(project.settings_path), lambda profile: create_provider(profile),
        ).routes
    }
    return endpoints["/api/sessions/{session_id}/memories/analyze"](scene.id)


@pytest.fixture
def scene(make_scene):
    return make_scene([("Saluto Lia.", "*Lia osserva il ponte.* «Hai visto Berto?» *chiede Lia.*")])


def test_end_of_scene_analysis_names_the_missing_model(project, scene, ollama_on):
    use_ollama(project, ollama_on)

    with pytest.raises(ProviderError) as raised:
        analyze(project, scene)

    assert (raised.value.key, raised.value.params) == ("error.ollama.model_missing", {"model": MISSING})
    assert read_scene_archive(project, project.read(scene.id)) == MemoryArchive()


def test_end_of_scene_analysis_says_ollama_is_off(project, scene, ollama_off):
    use_ollama(project, ollama_off)

    with pytest.raises(ProviderError) as raised:
        analyze(project, scene)

    assert raised.value.key == "error.ollama.unreachable"
    assert read_scene_archive(project, project.read(scene.id)) == MemoryArchive()


def test_settings_open_and_save_while_ollama_is_off(project, ollama_off):
    use_ollama(project, ollama_off, model="")
    routes = {
        (method, route.path.removeprefix("/api/settings")): route.endpoint
        for route in settings_router(project).routes for method in route.methods
    }
    snapshot = routes["GET", ""]()
    snapshot.settings.verbosity = "brief"

    saved = routes["PUT", ""](SettingsSnapshot.model_validate(snapshot.model_dump(mode="json")))
    assert saved.settings.verbosity == "brief"

    snapshot = routes["GET", ""]()
    snapshot.settings.game.model = "ministral:latest"
    with pytest.raises(AppError) as raised:
        routes["PUT", ""](SettingsSnapshot.model_validate(snapshot.model_dump(mode="json")))
    assert raised.value.key == "error.ollama_catalog.unreachable"


def test_models_list_without_restart_once_ollama_is_on(ollama_off, ollama_on):
    with pytest.raises(CatalogError) as raised:
        list_ollama_models(ollama_off)
    assert raised.value.key == "error.ollama_catalog.unreachable"

    assert list_ollama_models(ollama_on) == ["ministral:latest"]
