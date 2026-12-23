import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from http.client import HTTPException as HTTPResponseError
from pathlib import Path
from threading import Condition
from time import monotonic
from typing import Annotated, Literal, Protocol, TypedDict
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_serializer, model_validator

from app.core.models import Slug, Verbosity
from app.i18n import DEFAULT_LANGUAGE, AppError, Language


class ChatMessage(TypedDict):
    role: str
    content: str


class ProviderError(AppError):
    status_code = 502


# The grammar closes a list without a limit of its own here: small models can otherwise go on adding items, one for
# each message of a scene, until the output limit cuts the reply and the whole request is made again. Ollama does not
# show the schema to the model, so the bound cannot read as a target; our own validators trim the lists further.
GRAMMAR_MAX_ITEMS = 12


def bounded_lists(schema: object) -> object:
    """A copy of the JSON schema with every array that has no maxItems bounded to GRAMMAR_MAX_ITEMS."""
    if isinstance(schema, list):
        return [bounded_lists(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    bounded = {key: bounded_lists(value) for key, value in schema.items()}
    if bounded.get("type") == "array":
        bounded.setdefault("maxItems", GRAMMAR_MAX_ITEMS)
    return bounded


class ChatProvider(Protocol):
    def chat(self, messages: list[ChatMessage]) -> str:
        ...


@dataclass(frozen=True)
class ChatResult:
    content: str
    prompt_tokens: int | None = None
    done_reason: str | None = None
    # What the provider counted and timed for the reply: input_tokens and output_tokens, plus the provider's own
    # details (cached_tokens and reasoning_tokens from ChatGPT, load, input and output seconds from Ollama).
    usage: dict[str, int | float] = field(default_factory=dict)


def generate_chat(provider: ChatProvider, messages: list[ChatMessage]) -> ChatResult:
    with_usage = getattr(provider, "chat_with_usage", None)
    if callable(with_usage):
        return with_usage(messages)
    return ChatResult(provider.chat(messages))


def stream_chat(provider: ChatProvider, messages: list[ChatMessage]) -> Iterator[str | ChatResult]:
    """Yield the reply piece by piece as text, then the complete result.

    A provider without streaming yields its whole reply as a single piece.
    """
    stream = getattr(provider, "stream_chat", None)
    if callable(stream):
        yield from stream(messages)
        return
    result = generate_chat(provider, messages)
    yield result.content
    yield result


def generate_structured_chat(
    provider: ChatProvider, messages: list[ChatMessage], schema: dict,
) -> ChatResult:
    structured_chat = getattr(provider, "structured_chat", None)
    if callable(structured_chat):
        return structured_chat(messages, schema)
    return generate_chat(provider, messages)


class GenerationOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    temperature: float = Field(ge=0)
    top_p: float = Field(ge=0, le=1)
    top_k: int = Field(ge=0)
    min_p: float = Field(ge=0, le=1)
    repeat_penalty: float = Field(gt=0)
    num_ctx: int = Field(gt=0)
    num_predict: int = Field(gt=0)

    @model_validator(mode="after")
    def check_response_budget(self):
        if self.num_predict >= self.num_ctx:
            raise ValueError("num_predict must be less than num_ctx")
        return self


class GenerationParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    think: bool | str | None = None
    options: GenerationOptions


ProfileRole = Literal["game", "memory"]
PresetMode = Literal["default", "custom"]
ReasoningEffort = Literal["none", "minimal", "low", "medium", "high", "xhigh", "max"]


class ModelPresets(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default: GenerationParameters
    custom: dict[ProfileRole, GenerationParameters] = Field(default_factory=dict)


# Memory analyses need stable answers: the Memory profile's Default preset lowers the model's temperature.
MEMORY_TEMPERATURE = 0.1
CHATGPT_GAME_CONTEXT = 65536
CHATGPT_RESPONSE_RESERVE = 1024
# How long Ollama keeps the model in memory after a request: a duration such as "30m", or seconds (-1 for ever).
OLLAMA_KEEP_ALIVE = "30m"


def role_default(presets: ModelPresets, role: ProfileRole) -> GenerationParameters:
    """The Default preset of a model for one profile."""
    if role == "game":
        return presets.default
    options = presets.default.options.model_copy(update={"temperature": MEMORY_TEMPERATURE})
    return presets.default.model_copy(update={"options": options})


class GameProfile(GenerationParameters):
    provider: str
    base_url: HttpUrl | None = None
    # Empty until the player chooses a model in Options.
    model: Annotated[str, StringConstraints(strip_whitespace=True)] = ""
    preset: PresetMode = "default"
    reasoning_effort: ReasoningEffort | None = None

    @model_validator(mode="before")
    @classmethod
    def resolve_chatgpt_profile(cls, data):
        if isinstance(data, dict) and data.get("provider") == "chatgpt":
            # The game uses a conservative local compaction budget for cloud models.
            # This budget is independent of the parameters sent to the provider.
            return {
                **data, "base_url": None, "think": None, "preset": "default",
                "options": default_ollama_profile("game").options.model_copy(
                    update={"num_predict": CHATGPT_RESPONSE_RESERVE},
                ),
            }
        return data

    @model_validator(mode="after")
    def require_ollama_address(self):
        if self.provider != "chatgpt" and self.base_url is None:
            raise ValueError("base_url is required for this provider")
        return self

    @model_serializer(mode="wrap")
    def serialize_profile(self, handler):
        data = handler(self)
        if self.provider == "chatgpt":
            return {key: data[key] for key in ("provider", "model", "reasoning_effort") if key in data}
        data.pop("reasoning_effort", None)
        return data


def default_ollama_profile(role: ProfileRole) -> GameProfile:
    return GameProfile(
        provider="ollama",
        base_url=HttpUrl("http://127.0.0.1:11434"),
        think=False,
        options=GenerationOptions(
            temperature=0.85 if role == "game" else MEMORY_TEMPERATURE,
            top_p=0.95,
            top_k=40,
            min_p=0.05,
            repeat_penalty=1.05,
            num_ctx=32768,
            num_predict=1024,
        ),
    )


def default_memory_profile() -> GameProfile:
    return default_ollama_profile("memory")


# Settings of earlier versions, dropped when read: the scene mode left with the Narrator mode, the memory voice when
# the first person became the only one.
RETIRED_SETTINGS = ("scene_mode", "memory_voice")


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game: GameProfile
    memory: GameProfile = Field(default_factory=default_memory_profile)
    presets: dict[str, dict[str, ModelPresets]] = Field(default_factory=dict)
    ollama_profiles: dict[ProfileRole, GameProfile] = Field(default_factory=dict)
    chatgpt_game_context: int = Field(default=CHATGPT_GAME_CONTEXT, gt=CHATGPT_RESPONSE_RESERVE, strict=True)
    compaction_threshold: float = Field(default=0.8, gt=0, le=1, strict=True)
    language: Language = DEFAULT_LANGUAGE
    memory_data_collection: bool = False
    help_tooltips: bool = True
    verbosity: Verbosity = "balanced"
    last_campaign: Slug | None = None
    ollama_keep_alive: str | int = OLLAMA_KEEP_ALIVE

    @classmethod
    def read(cls, path: Path):
        return cls.from_file_contents(path.read_bytes())

    @model_validator(mode="before")
    @classmethod
    def drop_retired(cls, data):
        if isinstance(data, dict):
            data = {key: value for key, value in data.items() if key not in RETIRED_SETTINGS}
        return data

    @classmethod
    def from_file_contents(cls, contents: bytes):
        settings = cls.model_validate_json(contents)
        return settings.with_profiles(settings.game, settings.memory, use_saved_custom=True)

    def with_profiles(
        self, game: GameProfile, memory: GameProfile, *, use_saved_custom: bool = False
    ) -> "Settings":
        updated = self.model_copy(deep=True)
        profiles: dict[ProfileRole, GameProfile] = {"game": game, "memory": memory}
        for role, profile in profiles.items():
            if profile.provider == "chatgpt":
                previous = getattr(self, role)
                if previous.provider == "ollama":
                    updated.ollama_profiles[role] = previous
                if role == "game":
                    options = profile.options.model_copy(update={"num_ctx": self.chatgpt_game_context})
                    profiles[role] = profile.model_copy(update={"options": options})
                continue
            if profile.provider == "ollama":
                updated.ollama_profiles.pop(role, None)
            if not profile.model:
                continue
            by_model = updated.presets.setdefault(profile.provider, {})
            original = self.presets.get(profile.provider, {}).get(profile.model)
            saved = by_model.get(profile.model)
            submitted = GenerationParameters(think=profile.think, options=profile.options)
            mode = profile.preset

            if saved is None:
                saved = by_model[profile.model] = ModelPresets(default=submitted)
                mode = "default"
            elif original is None:
                # A second profile can select the same new model with different settings.
                mode = "default" if submitted in (saved.default, role_default(saved, role)) else "custom"

            parameters = role_default(saved, role)
            if mode == "custom":
                if use_saved_custom and original is not None:
                    parameters = saved.custom.get(role, parameters)
                else:
                    parameters = submitted
                saved.custom[role] = parameters

            profiles[role] = profile.model_copy(update={
                "preset": mode,
                "think": parameters.think,
                "options": parameters.options,
            })
        updated.game = profiles["game"]
        updated.memory = profiles["memory"]
        return updated


# True in the thread that runs the analyses queued by Save and continue.
BACKGROUND = ContextVar("background_model_request", default=False)


# A queued analysis starts only this long after the player's last call: the next turn would wait for all of it.
QUIET_SECONDS = 5


class ModelGate:
    """One model call at a time, where the player's calls go before the queued analyses.

    Each call unloads the other models, so concurrent calls would unload each other. A call already running is never
    interrupted: a player's call waits for it, then goes before every queued one. A queued call also waits until the
    player has made no call for quiet seconds, so that it runs while the player reads or writes rather than between
    the turns of a round.
    """

    def __init__(self, quiet: float = QUIET_SECONDS) -> None:
        self.condition = Condition()
        self.busy = False
        self.waiting = 0
        self.quiet = quiet
        self.player_done = float("-inf")

    def background_wait(self) -> float:
        """How long a queued call still has to wait for the quiet after the player's last call."""
        return self.player_done + self.quiet - monotonic()

    @contextmanager
    def call(self) -> Iterator[None]:
        background = BACKGROUND.get()
        with self.condition:
            if background:
                while self.busy or self.waiting or self.background_wait() > 0:
                    self.condition.wait(None if self.busy or self.waiting else self.background_wait())
            else:
                self.waiting += 1
                try:
                    self.condition.wait_for(lambda: not self.busy)
                finally:
                    self.waiting -= 1
            self.busy = True
        try:
            yield
        finally:
            with self.condition:
                self.busy = False
                if not background:
                    self.player_done = monotonic()
                self.condition.notify_all()


MODEL_GATE = ModelGate()
# The profiles whose model this process has asked Ollama for, by address and model, to unload them when it stops.
USED_MODELS: dict[tuple[str, str], GameProfile] = {}
logger = logging.getLogger(__name__)


class Ollama:
    def __init__(self, profile: GameProfile, keep_alive: str | int = OLLAMA_KEEP_ALIVE):
        self.profile = profile
        self.keep_alive = keep_alive

    def chat(self, messages: list[ChatMessage]) -> str:
        content = self.chat_with_usage(messages).content
        if not content:
            raise ProviderError("error.ollama.empty")
        return content

    def structured_chat(self, messages: list[ChatMessage], schema: dict) -> ChatResult:
        return self.chat_with_usage(messages, schema=schema)

    def endpoint(self, path: str) -> str:
        return str(self.profile.base_url).rstrip("/") + path

    def loaded_models(self, timeout: int) -> list[str]:
        with urlopen(self.endpoint("/api/ps"), timeout=timeout) as response:
            body = json.load(response)
        loaded = body.get("models") if isinstance(body, dict) else None
        entries = loaded if isinstance(loaded, list) else []
        names = (entry.get("model") or entry.get("name") for entry in entries if isinstance(entry, dict))
        return [name for name in names if name]

    def unload(self, name: str, timeout: int) -> None:
        request = Request(
            self.endpoint("/api/generate"),
            data=json.dumps({"model": name, "keep_alive": 0}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=timeout):
            pass

    def is_own_model(self, name: str) -> bool:
        return name in (self.profile.model, f"{self.profile.model}:latest")

    def prepare_server(self) -> None:
        """Unload every other model the server holds, so the GPU runs one model at a time."""
        for name in self.loaded_models(timeout=10):
            if not self.is_own_model(name):
                self.unload(name, timeout=60)
        USED_MODELS[str(self.profile.base_url), self.profile.model] = self.profile

    def request(self, messages: list[ChatMessage], *, stream: bool, schema: dict | None = None) -> Request:
        payload = {
            "model": self.profile.model,
            "messages": messages,
            "stream": stream,
            "options": self.profile.options.model_dump(),
            "keep_alive": self.keep_alive,
        }
        if self.profile.think is not None:
            payload["think"] = self.profile.think
        if schema is not None:
            payload["format"] = bounded_lists(schema)
        return Request(
            self.endpoint("/api/chat"),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

    def chat_with_usage(self, messages: list[ChatMessage], *, schema: dict | None = None) -> ChatResult:
        with MODEL_GATE.call(), ollama_errors(self.profile):
            self.prepare_server()
            with urlopen(self.request(messages, stream=False, schema=schema), timeout=300) as response:
                result = json.load(response)
        return final_result(result, checked_text(result))

    def stream_chat(self, messages: list[ChatMessage]) -> Iterator[str | ChatResult]:
        """Yield the reply as Ollama writes it, then the complete result."""
        pieces: list[str] = []
        with MODEL_GATE.call(), ollama_errors(self.profile):
            self.prepare_server()
            with urlopen(self.request(messages, stream=True), timeout=300) as response:
                for line in response:
                    if not line.strip():
                        continue
                    part = json.loads(line)
                    if not isinstance(part, dict):
                        raise ProviderError("error.ollama.unexpected")
                    if part.get("error"):
                        raise ProviderError("error.ollama.error", detail=part["error"])
                    message = part.get("message")
                    piece = message.get("content") if isinstance(message, dict) else None
                    if isinstance(piece, str) and piece:
                        pieces.append(piece)
                        yield piece
                    if part.get("done"):
                        content = "".join(pieces).strip()
                        if not content:
                            raise ProviderError("error.ollama.empty")
                        yield final_result(part, content)
                        return
        raise ProviderError("error.ollama.interrupted")


@contextmanager
def ollama_errors(profile: GameProfile) -> Iterator[None]:
    """Turn the failures of a request to Ollama into a ProviderError with a readable message."""
    try:
        yield
    except HTTPError as error:
        with error:
            try:
                body = json.loads(error.read(4096))
                detail = body.get("error") if isinstance(body, dict) else None
            except (UnicodeDecodeError, ValueError):
                detail = None
        if error.code == 404 and isinstance(detail, str) and "not found" in detail:
            raise ProviderError("error.ollama.model_missing", model=profile.model) from error
        raise ProviderError("error.ollama.http", code=error.code, detail=detail or error.reason) from error
    except URLError as error:
        raise ProviderError("error.ollama.unreachable", url=str(profile.base_url)) from error
    except (OSError, HTTPResponseError) as error:
        raise ProviderError("error.ollama.request_failed", reason=error) from error
    except (UnicodeDecodeError, ValueError) as error:
        raise ProviderError("error.ollama.unreadable") from error


def checked_text(result: object) -> str:
    if not isinstance(result, dict):
        raise ProviderError("error.ollama.unexpected")
    if result.get("error"):
        raise ProviderError("error.ollama.error", detail=result["error"])
    message = result.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        if result.get("done_reason") == "length" and isinstance(message, dict) and (
            content is None or isinstance(content, str)
        ):
            return ""
        raise ProviderError("error.ollama.empty")
    return content.strip()


def final_result(result: dict, content: str) -> ChatResult:
    prompt_count = result.get("prompt_eval_count")
    done_reason = result.get("done_reason")
    return ChatResult(
        content=content,
        prompt_tokens=prompt_count if type(prompt_count) is int and prompt_count > 0 else None,
        done_reason=done_reason if isinstance(done_reason, str) else None,
        usage=ollama_usage(result),
    )


def ollama_usage(result: dict) -> dict[str, int | float]:
    """The tokens Ollama counted for a reply and how long it took to load the model, read the prompt and write.

    The input tokens include the start of the prompt that Ollama reused from its cache: only the input seconds show it.
    """
    counts = {"input_tokens": result.get("prompt_eval_count"), "output_tokens": result.get("eval_count")}
    durations = {
        "load_seconds": result.get("load_duration"),
        "input_seconds": result.get("prompt_eval_duration"),
        "output_seconds": result.get("eval_duration"),
    }
    usage: dict[str, int | float] = {name: count for name, count in counts.items() if type(count) is int}
    usage.update({name: round(nanoseconds / 1e9, 2) for name, nanoseconds in durations.items()
                  if type(nanoseconds) is int})
    return usage


def unload_used_models() -> None:
    """Unload the models this process asked for, so none stays in memory after the app stops."""
    while USED_MODELS:
        _, profile = USED_MODELS.popitem()
        ollama = Ollama(profile)
        try:
            for name in ollama.loaded_models(timeout=3):
                if ollama.is_own_model(name):
                    ollama.unload(name, timeout=3)
        except (OSError, HTTPResponseError, ValueError) as error:
            logger.warning("Could not unload the model %s. %s", profile.model, error)


def create_provider(profile: GameProfile, keep_alive: str | int = OLLAMA_KEEP_ALIVE) -> ChatProvider:
    if not profile.model:
        raise ProviderError("error.provider.no_model", status_code=409)
    if profile.provider == "ollama":
        return Ollama(profile, keep_alive)
    raise ProviderError("error.provider.unsupported", provider=profile.provider)
