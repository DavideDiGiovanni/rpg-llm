import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPException as HTTPResponseError
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal, Protocol, TypedDict
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_serializer, model_validator

from app.core.models import SceneMode
from app.i18n import DEFAULT_LANGUAGE, AppError, Language


class ChatMessage(TypedDict):
    role: str
    content: str


class ProviderError(AppError):
    status_code = 502


class ChatProvider(Protocol):
    def chat(self, messages: list[ChatMessage]) -> str:
        ...


@dataclass(frozen=True)
class ChatResult:
    content: str
    prompt_tokens: int | None = None
    done_reason: str | None = None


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


# How the memory analysis writes memories: from outside in the third person, or recalled by the NPC.
MemoryVoice = Literal["third", "first"]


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
    memory_voice: MemoryVoice = "third"
    scene_mode: SceneMode = "narrator"

    @classmethod
    def read(cls, path: Path):
        return cls.from_file_contents(path.read_bytes())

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


# One model call at a time: each call unloads the other models, so concurrent calls would unload each other.
MODEL_LOCK = Lock()


class Ollama:
    def __init__(self, profile: GameProfile):
        self.profile = profile

    def chat(self, messages: list[ChatMessage]) -> str:
        content = self.chat_with_usage(messages).content
        if not content:
            raise ProviderError("error.ollama.empty")
        return content

    def structured_chat(self, messages: list[ChatMessage], schema: dict) -> ChatResult:
        return self.chat_with_usage(messages, schema=schema)

    def endpoint(self, path: str) -> str:
        return str(self.profile.base_url).rstrip("/") + path

    def unload_other_models(self) -> None:
        """Unload every model the server holds except the profile's, so the GPU runs one model at a time."""
        wanted = {self.profile.model, f"{self.profile.model}:latest"}
        with urlopen(self.endpoint("/api/ps"), timeout=10) as response:
            body = json.load(response)
        loaded = body.get("models") if isinstance(body, dict) else None
        for entry in loaded if isinstance(loaded, list) else []:
            name = (entry.get("model") or entry.get("name")) if isinstance(entry, dict) else None
            if not name or name in wanted:
                continue
            unload = Request(
                self.endpoint("/api/generate"),
                data=json.dumps({"model": name, "keep_alive": 0}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(unload, timeout=60):
                pass

    def request(self, messages: list[ChatMessage], *, stream: bool, schema: dict | None = None) -> Request:
        payload = {
            "model": self.profile.model,
            "messages": messages,
            "stream": stream,
            "options": self.profile.options.model_dump(),
        }
        if self.profile.think is not None:
            payload["think"] = self.profile.think
        if schema is not None:
            payload["format"] = schema
        return Request(
            self.endpoint("/api/chat"),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )

    def chat_with_usage(self, messages: list[ChatMessage], *, schema: dict | None = None) -> ChatResult:
        with MODEL_LOCK, ollama_errors(self.profile):
            self.unload_other_models()
            with urlopen(self.request(messages, stream=False, schema=schema), timeout=300) as response:
                result = json.load(response)
        return final_result(result, checked_text(result))

    def stream_chat(self, messages: list[ChatMessage]) -> Iterator[str | ChatResult]:
        """Yield the reply as Ollama writes it, then the complete result."""
        pieces: list[str] = []
        with MODEL_LOCK, ollama_errors(self.profile):
            self.unload_other_models()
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
    )


def create_provider(profile: GameProfile) -> ChatProvider:
    if not profile.model:
        raise ProviderError("error.provider.no_model", status_code=409)
    if profile.provider == "ollama":
        return Ollama(profile)
    raise ProviderError("error.provider.unsupported", provider=profile.provider)
