"""The prompts of the models, one folder per language in config/prompts/."""

from functools import cache
from pathlib import Path
from typing import Literal

import yaml

from app.core.models import MissingFile, ProjectDataError
from app.i18n import Language, fill
from app.paths import REPO_ROOT


PROMPTS_DIR = REPO_ROOT / "config" / "prompts"
# The short pieces of the prompts, such as headings and one-line rules, by key.
FRAGMENTS = "fragments.yaml"
PromptName = Literal[
    "roleplay", "roleplay_turns", "character_turn", "memory", "memory_style", "memory_first_person", "memory_style_first_person",
    "scene_summary", "opening", "pass_turn", "out_of_game", "entrance", "entrance_after_player", "exit",
    "narrator_turns", "turn_entrance", "turn_leaving", "world_update", "world_unify", "offscreen", "alias_links",
    "npc_draft", "profile", "memory_unify", "memory_rewrite", "memory_reorganize",
]


def read_prompt(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as error:
        raise MissingFile("error.storage.missing_file", path=f"{path.parent.name}/{path.name}") from error


def prompt_rules(prompt: PromptName, language: Language, **params: object) -> str:
    """A prompt file in the language, with its {name} placeholders filled."""
    return fill(read_prompt(PROMPTS_DIR / language / f"{prompt}.md"), **params)


def prompt_text(key: str, language: Language, **params: object) -> str:
    """A short piece of prompt in the language, with its {name} placeholders filled."""
    path = PROMPTS_DIR / language / FRAGMENTS
    try:
        modified = path.stat().st_mtime_ns
    except FileNotFoundError as error:
        raise MissingFile("error.storage.missing_file", path=f"{language}/{FRAGMENTS}") from error
    texts = fragments(path, modified)
    if key not in texts:
        raise ProjectDataError("error.storage.missing_prompt", key=key, language=language)
    return fill(texts[key], **params)


@cache
def fragments(path: Path, modified: int) -> dict[str, str]:
    """The fragments of a file, read again when it changes."""
    data = yaml.safe_load(read_prompt(path)) or {}
    if not isinstance(data, dict) or not all(isinstance(text, str) for text in data.values()):
        raise ProjectDataError("error.storage.invalid_prompts", path=f"{path.parent.name}/{path.name}")
    return {key: text.strip() for key, text in data.items()}


def names_text(language: Language, names: list[str]) -> str:
    """The names as a list in the prompt language: «Ada, Berto and Carla»."""
    if len(names) == 1:
        return names[0]
    return prompt_text("list.and", language, items=", ".join(names[:-1]), last=names[-1])
