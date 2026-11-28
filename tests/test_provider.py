import io
import json

from app import provider
from app.provider import GameProfile, GenerationOptions, Ollama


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


def test_model_without_tag_matches_latest(monkeypatch):
    calls = fake_server(monkeypatch, ["gemma4-e4b-32k:latest"])

    list(Ollama(profile("gemma4-e4b-32k")).stream_chat([{"role": "user", "content": "Ciao"}]))

    assert [path for path, _ in calls] == ["/api/ps", "/api/chat"]
