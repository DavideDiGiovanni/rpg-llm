"""Model catalog and streamed Responses API requests using a ChatGPT plan."""

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from time import monotonic
from typing import get_args
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from pydantic import BaseModel, Field

from app.core.training_data import append_jsonl
from app.i18n import AppError
from app.llm.chatgpt_auth import ChatGPTAuth
from app.llm.provider import ChatMessage, ChatResult, GameProfile, ProviderError, ReasoningEffort


API = "https://api.openai.com/v1"
EFFORTS = get_args(ReasoningEffort)
# The plan catalog can omit per-model capabilities. These are documented Responses API levels.
DOCUMENTED_EFFORTS = {
    "gpt-6.1-terra": ("none", "low", "medium", "high", "xhigh", "max"),
    "gpt-6-luna": ("none", "low", "medium", "high", "xhigh", "max"),
    "gpt-6.2-sol": ("low", "medium", "high", "xhigh", "max"),
}
logger = logging.getLogger(__name__)


def usage_log_path(root: Path) -> Path:
    """Where every ChatGPT call is counted, to know what the app spends of the account."""
    return root / ".local" / "logs" / "chatgpt-usage.jsonl"


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_request(request: Request, *, timeout: int):
    return build_opener(NoRedirects()).open(request, timeout=timeout)


class ChatGPTModel(BaseModel):
    id: str
    name: str
    reasoning_efforts: list[ReasoningEffort] = Field(default_factory=list)


def response_error(error: object, auth: ChatGPTAuth, access_token: str, status: int | None = None) -> ProviderError:
    logger.warning("ChatGPT request failed (HTTP status %s): %s", status, error)
    code = error.get("code") if isinstance(error, dict) else None
    if code in ("invalid_token", "token_revoked"):
        auth.invalidate(access_token)
        return ProviderError("error.chatgpt.auth_required", status_code=401)
    if code == "subscription_sharing_usage_limit_exceeded" or (status == 429 and not code):
        return ProviderError("error.chatgpt.usage_limit", status_code=429)
    if code in ("subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable") or status == 503:
        return ProviderError("error.chatgpt.usage_unavailable", status_code=503)
    if code == "subscription_sharing_user_not_eligible" or status == 403:
        return ProviderError("error.chatgpt.ineligible", status_code=403)
    if code == "subscription_sharing_invalid_user" or status == 401:
        return ProviderError("error.chatgpt.auth_required", status_code=401)
    if isinstance(error, dict) and error.get("param") in ("reasoning", "reasoning.effort"):
        return ProviderError("error.chatgpt.effort_unavailable", status_code=422)
    return ProviderError("error.chatgpt.response_failed")


@contextmanager
def request_errors(auth: ChatGPTAuth, access_token: str) -> Iterator[None]:
    try:
        yield
    except HTTPError as error:
        with error:
            try:
                body = json.loads(error.read(8192))
                detail = body.get("error") if isinstance(body, dict) else None
            except (OSError, HTTPException, ValueError):
                detail = None
        raise response_error(detail, auth, access_token, error.code) from error
    except (URLError, OSError, HTTPException) as error:
        raise ProviderError("error.chatgpt.unreachable") from error
    except (UnicodeError, ValueError) as error:
        raise ProviderError("error.chatgpt.unreadable") from error


def auth_token(auth: ChatGPTAuth) -> str:
    try:
        return auth.access_token()
    except AppError as error:
        raise ProviderError(error.key, status_code=error.status_code, **error.params) from error


def list_chatgpt_models(auth: ChatGPTAuth) -> list[ChatGPTModel]:
    token = auth_token(auth)
    request = Request(API + "/models", headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    })
    with request_errors(auth, token), open_request(request, timeout=20) as response:
        body = json.load(response)
    items = body.get("models") if isinstance(body, dict) else None
    if not isinstance(items, list):
        raise ProviderError("error.chatgpt.catalog")
    models = {}
    for item in items:
        if not isinstance(item, dict) or item.get("visibility") != "list":
            continue
        model, name = item.get("slug"), item.get("display_name")
        if not isinstance(model, str) or not model or not isinstance(name, str):
            continue
        levels = item.get("supported_reasoning_levels")
        documented = DOCUMENTED_EFFORTS.get(model, ())
        supported = {
            entry.get("effort") for entry in levels if isinstance(entry, dict)
            and isinstance(entry.get("effort"), str)
        } if isinstance(levels, list) else set(documented)
        # The plan picker can omit the documented way to disable reasoning.
        if "none" in documented:
            supported.add("none")
        models[model] = ChatGPTModel(
            id=model, name=name or model, reasoning_efforts=[effort for effort in EFFORTS if effort in supported],
        )
    return list(models.values())


def stream_events(lines: Iterator[bytes]) -> Iterator[dict]:
    """Decode complete SSE events, including fragmented data fields."""
    data: list[bytes] = []
    for line in lines:
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            data.append(line[5:].removeprefix(b" "))
        elif not line and data:
            raw = b"\n".join(data)
            data.clear()
            if raw == b"[DONE]":
                return
            event = json.loads(raw)
            if not isinstance(event, dict):
                raise ProviderError("error.chatgpt.unreadable")
            yield event


def completed_result(response: dict, pieces: list[str], *, incomplete: bool) -> ChatResult:
    if incomplete:
        details = response.get("incomplete_details")
        if not isinstance(details, dict) or details.get("reason") != "max_output_tokens":
            logger.warning("ChatGPT reply left incomplete: %s", details)
            raise ProviderError("error.chatgpt.response_failed")
    content = "".join(pieces).strip()
    if not content and not incomplete:
        raise ProviderError("error.chatgpt.empty")
    usage = response.get("usage")
    tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
    return ChatResult(
        content, tokens if type(tokens) is int and tokens > 0 else None, "length" if incomplete else "stop",
        usage_record(response),
    )


def usage_record(response: dict | None) -> dict[str, int]:
    """The tokens the API counted for a call: input (with the cached part), output (with the reasoning part)."""
    usage = response.get("usage") if isinstance(response, dict) else None
    if not isinstance(usage, dict):
        return {}
    input_details = usage.get("input_tokens_details")
    output_details = usage.get("output_tokens_details")
    counts = {
        "input_tokens": usage.get("input_tokens"),
        "cached_tokens": input_details.get("cached_tokens") if isinstance(input_details, dict) else None,
        "output_tokens": usage.get("output_tokens"),
        "reasoning_tokens": output_details.get("reasoning_tokens") if isinstance(output_details, dict) else None,
    }
    return {name: count for name, count in counts.items() if type(count) is int}


class ChatGPT:
    def __init__(self, profile: GameProfile, auth: ChatGPTAuth, usage_log: Path | None = None):
        self.profile = profile
        self.auth = auth
        self.usage_log = usage_log

    def log_usage(self, started: float, status: str, response: dict | None, *, structured: bool) -> None:
        if self.usage_log is None:
            return
        append_jsonl(self.usage_log, {
            "time": datetime.now(UTC).isoformat(timespec="seconds"), "model": self.profile.model,
            "effort": self.profile.reasoning_effort, "structured": structured, "status": status,
            "seconds": round(monotonic() - started, 1), **usage_record(response),
        })

    def request(self, messages: list[ChatMessage], access_token: str, schema: dict | None) -> Request:
        payload = {
            "model": self.profile.model,
            "input": [
                {**message, "role": "developer"} if message["role"] == "system" else message
                for message in messages
            ],
            "store": False,
            "stream": True,
        }
        if self.profile.reasoning_effort is not None:
            payload["reasoning"] = {"effort": self.profile.reasoning_effort}
        if schema is not None:
            # Our validators enforce the original schema, which also uses optional fields.
            payload["text"] = {"format": {"type": "json_schema", "name": "rpg_result", "schema": schema, "strict": False}}
        return Request(
            API + "/responses",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            },
        )

    def chat(self, messages: list[ChatMessage]) -> str:
        return self.chat_with_usage(messages).content

    def chat_with_usage(self, messages: list[ChatMessage], *, schema: dict | None = None) -> ChatResult:
        for piece in self.stream_chat(messages, schema=schema):
            if isinstance(piece, ChatResult):
                return piece
        raise ProviderError("error.chatgpt.interrupted")

    def structured_chat(self, messages: list[ChatMessage], schema: dict) -> ChatResult:
        return self.chat_with_usage(messages, schema=schema)

    def stream_chat(self, messages: list[ChatMessage], *, schema: dict | None = None) -> Iterator[str | ChatResult]:
        started = monotonic()
        status, response = "interrupted", None
        try:
            for piece in self.stream_events(messages, schema):
                if isinstance(piece, dict):
                    status, response = piece["status"], piece["response"]
                else:
                    yield piece
        except ProviderError as error:
            status = error.key
            raise
        finally:
            # A caller that stops reading early (GeneratorExit) is logged as interrupted: the request was still sent.
            self.log_usage(started, status, response, structured=schema is not None)

    def stream_events(self, messages: list[ChatMessage], schema: dict | None) -> Iterator[str | ChatResult | dict]:
        pieces: list[str] = []
        token = auth_token(self.auth)
        request = self.request(messages, token, schema)
        with request_errors(self.auth, token), open_request(request, timeout=300) as response:
            for event in stream_events(iter(response)):
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    piece = event.get("delta")
                    if not isinstance(piece, str):
                        raise ProviderError("error.chatgpt.unreadable")
                    pieces.append(piece)
                    yield piece
                elif kind in ("response.completed", "response.incomplete", "response.failed"):
                    result = event.get("response")
                    if not isinstance(result, dict):
                        raise ProviderError("error.chatgpt.unreadable")
                    if kind == "response.failed":
                        yield {"status": "failed", "response": result}
                        raise response_error(result.get("error"), self.auth, token)
                    yield {"status": kind.removeprefix("response."), "response": result}
                    yield completed_result(result, pieces, incomplete=kind == "response.incomplete")
                    return
                elif kind == "error":
                    raise response_error(event.get("error", event), self.auth, token)
        raise ProviderError("error.chatgpt.interrupted")
