import io
import json

import pytest

from app.llm import chatgpt_provider
from app.llm.provider import ChatResult, GameProfile, ProviderError, Settings, default_ollama_profile


def test_chatgpt_profile_saves_without_ollama_fields():
    game = default_ollama_profile("game").model_copy(update={"model": "gemma4:e4b"})
    current = Settings(game=game).with_profiles(game, default_ollama_profile("memory"))
    cloud = GameProfile(provider="chatgpt", model="gpt-6.1-terra", reasoning_effort="none")
    updated = current.with_profiles(cloud, current.memory)
    saved = updated.model_dump(mode="json")

    assert saved["game"] == {"provider": "chatgpt", "model": "gpt-6.1-terra", "reasoning_effort": "none"}
    assert saved["ollama_profiles"]["game"]["base_url"] == str(game.base_url)
    restored = Settings.from_file_contents(updated.model_dump_json().encode())
    assert restored.game.options.num_ctx == 65536
    assert restored.ollama_profiles["game"] == current.game


def test_chatgpt_game_context_loads_from_settings_independently_of_memory():
    profile = {"provider": "chatgpt", "model": "gpt-6.1-terra"}
    settings = Settings.from_file_contents(json.dumps({
        "game": profile, "memory": profile, "chatgpt_game_context": 131072,
    }).encode())

    assert settings.game.options.num_ctx == 131072
    assert settings.memory.options.num_ctx == 32768


def test_chatgpt_catalog_adds_documented_none_when_the_plan_picker_omits_it(monkeypatch):
    class Auth:
        def access_token(self):
            return "local-test-token"

    model_ids = ["gpt-6.1-terra", "gpt-6-luna", "gpt-6.2-sol"]
    body = json.dumps({"models": [
        {
            "slug": model_id, "display_name": model_id, "visibility": "list",
            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "max"}],
        }
        for model_id in model_ids
    ]}).encode()
    monkeypatch.setattr(chatgpt_provider, "open_request", lambda request, *, timeout: io.BytesIO(body))

    models = chatgpt_provider.list_chatgpt_models(Auth())

    assert [model.reasoning_efforts for model in models] == [
        ["none", "low", "max"], ["none", "low", "max"], ["low", "max"],
    ]


def test_chatgpt_stream_uses_responses_payload_and_reports_usage(monkeypatch):
    class Auth:
        def access_token(self):
            return "local-test-token"

    def fake_response(request, *, timeout):
        assert request.full_url == "https://api.openai.com/v1/responses"
        assert request.get_header("Authorization") == "Bearer local-test-token"
        assert json.loads(request.data) == {
            "model": "gpt-6.1-terra",
            "input": [{"role": "developer", "content": "Narrate."}, {"role": "user", "content": "I wait."}],
            "store": False,
            "stream": True,
            "reasoning": {"effort": "none"},
        }
        return io.BytesIO(
            b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"She listens."}\n\n'
            b'data: {"type":"response.completed","response":{"usage":{"input_tokens":25}}}\n\n'
        )

    monkeypatch.setattr(chatgpt_provider, "open_request", fake_response)
    cloud = GameProfile(provider="chatgpt", model="gpt-6.1-terra", reasoning_effort="none")
    provider = chatgpt_provider.ChatGPT(cloud, Auth())

    assert list(provider.stream_chat([
        {"role": "system", "content": "Narrate."}, {"role": "user", "content": "I wait."},
    ])) == ["She listens.", ChatResult("She listens.", 25, "stop", {"input_tokens": 25})]


@pytest.mark.parametrize(("event", "logged"), [
    ({"type": "response.failed", "response": {"error": {"code": "server_error", "message": "Try again."}}},
     "server_error"),
    ({"type": "response.incomplete", "response": {"incomplete_details": {"reason": "content_filter"}}},
     "content_filter"),
])
def test_chatgpt_failures_log_the_reason_given_by_the_service(monkeypatch, caplog, event, logged):
    class Auth:
        def access_token(self):
            return "local-test-token"

    body = f"data: {json.dumps(event)}\n\n".encode()
    monkeypatch.setattr(chatgpt_provider, "open_request", lambda request, *, timeout: io.BytesIO(body))
    provider = chatgpt_provider.ChatGPT(GameProfile(provider="chatgpt", model="gpt-6.2-sol"), Auth())

    with pytest.raises(ProviderError) as error:
        provider.chat([{"role": "user", "content": "I wait."}])

    assert error.value.key == "error.chatgpt.response_failed"
    assert logged in caplog.text


def test_chatgpt_error_events_report_the_code_nested_in_them(monkeypatch):
    class Auth:
        def access_token(self):
            return "local-test-token"

    event = {"type": "error", "sequence_number": 3, "error": {"code": "subscription_sharing_usage_limit_exceeded"}}
    body = f"data: {json.dumps(event)}\n\n".encode()
    monkeypatch.setattr(chatgpt_provider, "open_request", lambda request, *, timeout: io.BytesIO(body))
    provider = chatgpt_provider.ChatGPT(GameProfile(provider="chatgpt", model="gpt-6.2-sol"), Auth())

    with pytest.raises(ProviderError) as error:
        provider.chat([{"role": "user", "content": "I wait."}])

    assert error.value.key == "error.chatgpt.usage_limit"


def chatgpt_request(client: str, host: str):
    from starlette.requests import Request

    return Request({
        "type": "http", "method": "POST", "scheme": "http", "path": "/api/chatgpt/connect", "query_string": b"",
        "headers": [(b"host", host.encode())], "client": (client, 50000), "server": (host.split(":")[0], 8000),
    })


def test_lan_devices_use_the_saved_chatgpt_connection_but_only_the_server_signs_in(tmp_path):
    from app.core.storage import Project
    from app.i18n import AppError
    from app.llm.settings_api import chatgpt_router, local_chatgpt_request

    local_chatgpt_request(chatgpt_request("127.0.0.1", "127.0.0.1:8000"))
    with pytest.raises(AppError):
        local_chatgpt_request(chatgpt_request("192.168.1.20", "192.168.1.10:8000"))

    router = chatgpt_router(Project(tmp_path), auth=None)
    signed_in_only = {
        route.path for route in router.routes
        if any(dependency.call is local_chatgpt_request for dependency in route.dependant.dependencies)
    }
    assert signed_in_only == {"/api/chatgpt/connect", "/api/chatgpt/disconnect"}


def test_every_chatgpt_call_is_counted_in_the_usage_log(monkeypatch, tmp_path):
    class Auth:
        def access_token(self):
            return "local-test-token"

    answers = [
        (
            b'data: {"type":"response.output_text.delta","delta":"Ok."}\n\n'
            b'data: {"type":"response.completed","response":{"usage":{"input_tokens":100,'
            b'"input_tokens_details":{"cached_tokens":40},"output_tokens":30,'
            b'"output_tokens_details":{"reasoning_tokens":20}}}}\n\n'
        ),
        b'data: {"type":"error","error":{"code":"subscription_sharing_usage_limit_exceeded"}}\n\n',
    ]
    monkeypatch.setattr(chatgpt_provider, "open_request", lambda request, *, timeout: io.BytesIO(answers.pop(0)))
    log = chatgpt_provider.usage_log_path(tmp_path)
    provider = chatgpt_provider.ChatGPT(
        GameProfile(provider="chatgpt", model="gpt-6.2-sol", reasoning_effort="low"), Auth(), log,
    )

    provider.structured_chat([{"role": "user", "content": "Go."}], {"type": "object"})
    with pytest.raises(ProviderError):
        provider.chat([{"role": "user", "content": "Go."}])

    done, refused = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
    assert {key: done[key] for key in (
        "model", "effort", "structured", "status", "input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens",
    )} == {
        "model": "gpt-6.2-sol", "effort": "low", "structured": True, "status": "completed", "input_tokens": 100,
        "cached_tokens": 40, "output_tokens": 30, "reasoning_tokens": 20,
    }
    assert (refused["status"], refused["structured"], "input_tokens" in refused) == (
        "error.chatgpt.usage_limit", False, False,
    )


def test_the_usage_report_adds_up_each_day(tmp_path):
    from app.llm.usage_report import daily_usage, report

    log = tmp_path / "usage.jsonl"
    log.write_text("\n".join(json.dumps(record) for record in [
        {"time": "2026-12-15T10:00:00+00:00", "status": "completed", "input_tokens": 100, "output_tokens": 10},
        {"time": "2026-12-15T11:00:00+00:00", "status": "error.chatgpt.usage_limit"},
        {"time": "2026-12-16T09:00:00+00:00", "status": "completed", "input_tokens": 5, "reasoning_tokens": 3},
    ]) + "\nnot json\n", encoding="utf-8")

    days = daily_usage(log)
    assert (days["2026-12-15"]["calls"], days["2026-12-15"]["failed"], days["2026-12-15"]["input_tokens"]) == (2, 1, 100)
    assert set(daily_usage(log, "2026-12-16")) == {"2026-12-16"}
    assert report(days).splitlines()[-1].split() == ["total", "3", "1", "105", "0", "10", "3"]
    assert report(daily_usage(tmp_path / "missing.jsonl")) == "No ChatGPT calls recorded."
