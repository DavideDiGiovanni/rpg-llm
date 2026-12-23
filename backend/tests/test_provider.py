import asyncio
import io
import json

import pytest

from app.llm import provider
from app.llm.provider import GameProfile, GenerationOptions, Ollama
from app.main import create_app
from app.paths import REPO_ROOT


def profile(model: str) -> GameProfile:
    return GameProfile(
        provider="ollama",
        base_url="http://127.0.0.1:11434",
        model=model,
        think=False,
        options=GenerationOptions(
            temperature=0.1, top_p=0.95, top_k=40, min_p=0.05, repeat_penalty=1.05, num_ctx=4096, num_predict=256,
        ),
    )


def fake_server(monkeypatch, loaded: list[str]) -> list[tuple[str, dict | None]]:
    calls: list[tuple[str, dict | None]] = []

    def urlopen(request, timeout):
        url = request if isinstance(request, str) else request.full_url
        body = None if isinstance(request, str) else json.loads(request.data)
        calls.append((url.removeprefix("http://127.0.0.1:11434"), body))
        if url.endswith("/api/ps"):
            return io.BytesIO(json.dumps({"models": [{"name": name, "model": name} for name in loaded]}).encode())
        if url.endswith("/api/generate"):
            return io.BytesIO(b"{}")
        reply = {"message": {"content": "Risposta."}, "done": True, "prompt_eval_count": 12}
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(provider, "urlopen", urlopen)
    return calls


def test_chat_unloads_other_models_first(monkeypatch):
    calls = fake_server(monkeypatch, ["gemma4:12b", "gemma4-e4b-32k:latest"])

    assert Ollama(profile("gemma4:12b")).chat([{"role": "user", "content": "Ciao"}]) == "Risposta."

    assert [path for path, _ in calls] == ["/api/ps", "/api/generate", "/api/chat"]
    assert calls[1][1] == {"model": "gemma4-e4b-32k:latest", "keep_alive": 0}


def test_chat_asks_to_keep_the_model_loaded(monkeypatch):
    calls = fake_server(monkeypatch, [])

    provider.create_provider(profile("gemma4:12b"), -1).chat([{"role": "user", "content": "Ciao"}])

    assert calls[-1][1]["keep_alive"] == -1


def test_structured_chat_bounds_the_lists_without_a_limit(monkeypatch):
    calls = fake_server(monkeypatch, [])
    item = {"type": "object", "properties": {"tags": {"type": "array", "items": {"type": "string"}}}}
    schema = {"type": "object", "properties": {
        "items": {"type": "array", "items": {"$ref": "#/$defs/Item"}},
        "picks": {"type": "array", "items": {"type": "integer"}, "maxItems": 3},
    }, "$defs": {"Item": item}}

    Ollama(profile("gemma4:12b")).structured_chat([{"role": "user", "content": "Ciao"}], schema)

    sent = calls[-1][1]["format"]
    assert sent["properties"]["items"]["maxItems"] == provider.GRAMMAR_MAX_ITEMS
    assert sent["properties"]["picks"]["maxItems"] == 3
    assert sent["$defs"]["Item"]["properties"]["tags"]["maxItems"] == provider.GRAMMAR_MAX_ITEMS
    assert "maxItems" not in schema["properties"]["items"]


def test_stopping_the_app_unloads_only_the_models_it_used(project, monkeypatch):
    calls = fake_server(monkeypatch, ["gemma4:12b", "other:latest"])
    Ollama(profile("gemma4:12b")).chat([{"role": "user", "content": "Ciao"}])
    calls.clear()
    app = create_app(project.root)

    async def start_and_stop():
        async with app.router.lifespan_context(app):
            assert calls == []

    asyncio.run(start_and_stop())

    assert calls == [("/api/ps", None), ("/api/generate", {"model": "gemma4:12b", "keep_alive": 0})]


def test_model_without_tag_matches_latest(monkeypatch):
    calls = fake_server(monkeypatch, ["gemma4-e4b-32k:latest"])

    list(Ollama(profile("gemma4-e4b-32k")).stream_chat([{"role": "user", "content": "Ciao"}]))

    assert [path for path, _ in calls] == ["/api/ps", "/api/chat"]


@pytest.mark.parametrize("reason", ["length", "stop"])
def test_chat_exposes_truncation_even_without_visible_text(monkeypatch, reason):
    def urlopen(request, timeout):
        if isinstance(request, str) and request.endswith("/api/ps"):
            return io.BytesIO(b'{"models":[]}')
        reply = {"message": {"content": "", "thinking": "..."}, "done": True, "done_reason": reason}
        return io.BytesIO(json.dumps(reply).encode())

    monkeypatch.setattr(provider, "urlopen", urlopen)
    ollama = Ollama(profile("gemma4:12b"))
    messages = [{"role": "user", "content": "Ciao"}]
    if reason == "length":
        assert ollama.chat_with_usage(messages) == provider.ChatResult(content="", done_reason="length")
    else:
        with pytest.raises(provider.ProviderError):
            ollama.chat_with_usage(messages)


def test_memory_default_preset_lowers_the_temperature():
    game = GameProfile(
        provider="ollama", base_url="http://127.0.0.1:11434", model="gemma4:e4b", think=False,
        options=GenerationOptions(
            temperature=0.85, top_p=0.95, top_k=40, min_p=0.05, repeat_penalty=1.05, num_ctx=32768, num_predict=1024,
        ),
    )
    settings = provider.Settings(game=game, memory=game).with_profiles(game, game)
    assert settings.game.options.temperature == 0.85 and settings.game.preset == "default"
    assert settings.memory.options.temperature == provider.MEMORY_TEMPERATURE
    assert settings.memory.preset == "default"
    assert settings.presets["ollama"]["gemma4:e4b"].default.options.temperature == 0.85


def test_example_settings_name_no_model():
    settings = provider.Settings.read(REPO_ROOT / "config" / "settings.example.json")

    assert (settings.game.model, settings.memory.model, settings.presets) == ("", "", {})
    with pytest.raises(provider.ProviderError) as raised:
        provider.create_provider(settings.game)
    assert raised.value.key == "error.provider.no_model"


def test_missing_model_names_the_model(monkeypatch):
    def urlopen(request, timeout):
        if isinstance(request, str):
            return io.BytesIO(b'{"models": []}')
        body = io.BytesIO(b'{"error": "model \'gemma4:12b\' not found"}')
        raise provider.HTTPError(request.full_url, 404, "Not Found", {}, body)

    monkeypatch.setattr(provider, "urlopen", urlopen)

    with pytest.raises(provider.ProviderError) as raised:
        Ollama(profile("gemma4:12b")).chat([{"role": "user", "content": "Ciao"}])
    assert (raised.value.key, raised.value.params) == ("error.ollama.model_missing", {"model": "gemma4:12b"})


def test_unreachable_ollama_names_the_address(monkeypatch):
    def urlopen(request, timeout):
        raise provider.URLError(ConnectionRefusedError("Connection refused"))

    monkeypatch.setattr(provider, "urlopen", urlopen)

    with pytest.raises(provider.ProviderError) as raised:
        Ollama(profile("gemma4:12b")).chat([{"role": "user", "content": "Ciao"}])
    assert (raised.value.key, raised.value.params) == ("error.ollama.unreachable", {"url": "http://127.0.0.1:11434/"})


def streaming_server(monkeypatch, lines: list[object]) -> None:
    def urlopen(request, timeout):
        if isinstance(request, str):
            return io.BytesIO(b'{"models": []}')
        encoded = [line if isinstance(line, bytes) else json.dumps(line).encode() for line in lines]
        return io.BytesIO(b"\n".join(encoded))

    monkeypatch.setattr(provider, "urlopen", urlopen)


def stream(model: str = "gemma4:12b"):
    return Ollama(profile(model)).stream_chat([{"role": "user", "content": "Ciao"}])


def test_stream_yields_the_pieces_then_the_result(monkeypatch):
    streaming_server(monkeypatch, [
        {"message": {"content": "Buona"}, "done": False},
        b"",
        {"message": {"content": "sera. "}, "done": False},
        {"message": {"content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 3,
         "load_duration": 1_500_000_000, "prompt_eval_duration": 250_000_000, "eval_duration": 125_000_000},
    ])

    usage = {"input_tokens": 12, "output_tokens": 3, "load_seconds": 1.5, "input_seconds": 0.25, "output_seconds": 0.12}
    assert list(stream()) == [
        "Buona", "sera. ", provider.ChatResult(content="Buonasera.", prompt_tokens=12, done_reason="stop", usage=usage),
    ]


@pytest.mark.parametrize(("lines", "key"), [
    ([{"message": {"content": "Buona"}, "done": False}], "error.ollama.interrupted"),
    ([{"error": "out of memory"}], "error.ollama.error"),
    ([{"message": {"content": " "}, "done": True}], "error.ollama.empty"),
    ([["not", "an", "object"]], "error.ollama.unexpected"),
    ([b"{broken"], "error.ollama.unreadable"),
])
def test_stream_reports_a_broken_reply(monkeypatch, lines, key):
    streaming_server(monkeypatch, lines)

    with pytest.raises(provider.ProviderError) as raised:
        list(stream())
    assert raised.value.key == key
