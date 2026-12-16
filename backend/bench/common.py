"""What the benchmark tasks share: the temporary project, the models and the result of one attempt."""
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.storage import Project
from app.llm.chatgpt_auth import ChatGPTAuth
from app.llm.chatgpt_provider import ChatGPT, usage_log_path
from app.llm.provider import GameProfile, ProviderError, Settings, create_provider
from app.paths import REPO_ROOT


HERE = Path(__file__).parent


@dataclass
class Attempt:
    """One run of a case: the lines to show, the seconds, the failed deterministic checks and what the judge reads."""

    lines: list[str]
    seconds: float
    failures: list[str]
    sources: dict[str, Any]


def temporary_project(directory: Path) -> Project:
    shutil.copytree(HERE / "fixtures" / "worlds", directory / "worlds")
    (directory / "config").mkdir()
    real_settings = REPO_ROOT / "config" / "settings.json"
    shutil.copy(real_settings if real_settings.exists() else REPO_ROOT / "config" / "settings.example.json",
                directory / "config" / "settings.json")
    return Project(directory)


def memory_profile(settings: Settings, model: str | None) -> GameProfile:
    """The configured Memory profile, or the Ollama one with another model."""
    if model:
        return settings.ollama_profiles["memory"].model_copy(update={"model": model})
    return settings.memory


def provider_factory(profile: GameProfile):
    auth = ChatGPTAuth(REPO_ROOT)
    return ChatGPT(profile, auth, usage_log_path(REPO_ROOT)) if profile.provider == "chatgpt" else create_provider(profile)


# ChatGPT sometimes answers «usage limit reached» to one request and accepts the next one a moment later.
LIMIT_RETRIES = 4
LIMIT_WAIT_SECONDS = 20


def retrying[T](call: Callable[[], T]) -> T:
    """Run a model call again, after a pause, when ChatGPT says its usage limit is reached."""
    for attempt in range(LIMIT_RETRIES + 1):
        try:
            return call()
        except ProviderError as error:
            if error.key != "error.chatgpt.usage_limit":
                raise
            if attempt == LIMIT_RETRIES:
                raise
            print(f"    usage limit reported, trying again in {LIMIT_WAIT_SECONDS}s ({attempt + 1}/{LIMIT_RETRIES})")
            time.sleep(LIMIT_WAIT_SECONDS)
    raise AssertionError("unreachable")
