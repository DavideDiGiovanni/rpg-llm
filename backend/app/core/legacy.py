"""The Italian layout of the worlds, used before the English names, converted on disk and on import."""

import logging
import re
from collections.abc import Sequence
from pathlib import Path
from shutil import copy2, rmtree

from app.core.storage import CAMPAIGNS, CARD_FILE, LOCATIONS, ORDER_FILE, WORLDS


LEGACY_WORLDS = "mondi"
TOP_FOLDERS = {
    "lore.md": "world.md", "luoghi": LOCATIONS, "personaggi": "characters", "giocatori": "players",
    "mappe": "maps", "campagne": CAMPAIGNS,
}
# The old card file of each folder of cards.
CARDS = {LOCATIONS: "luogo.md", "characters": "character.md", "players": "player.md"}
CAMPAIGN_FILES = {
    "campagna.json": "campaign.json", "alias.json": "aliases.json", "stato.json": "world_state.json",
    "stato.md": "world_state.md", "scena.json": "scene.json", "scene": "scenes",
}
NPC_FILES = {"memorie.json": "memories.json", "memorie.md": "memories.md", "appunti.md": "notes.md"}
LINK_TARGET = re.compile(r"(\]\()([^)\s]+)(\))")
logger = logging.getLogger(__name__)


def campaign_path(parts: Sequence[str]) -> tuple[str, ...]:
    """A path inside a campaign folder, or inside one of its saves, with the English names."""
    head, rest = parts[0], tuple(parts[1:])
    if head == "checkpoint" and len(rest) > 1:
        return ("checkpoints", rest[0], *campaign_path(rest[1:]))
    if head == "personaggi" and len(rest) > 1:
        return ("characters", rest[0], *(NPC_FILES.get(part, part) for part in rest[1:]))
    return (CAMPAIGN_FILES.get(head, head), *rest)


def modern_path(parts: Sequence[str]) -> tuple[str, ...]:
    """A path relative to a world folder, from the Italian names to the English ones."""
    if not parts:
        return ()
    head, rest = TOP_FOLDERS.get(parts[0], parts[0]), list(parts[1:])
    if head == CAMPAIGNS and len(rest) > 1:
        return (head, rest[0], *campaign_path(rest[1:]))
    if head in CARDS and rest:
        rest[-1] = {CARDS[head]: CARD_FILE, "ordine.json": ORDER_FILE}.get(rest[-1], rest[-1])
    return (head, *rest)


def modern_link(target: str) -> str:
    """A relative link between cards, from the Italian names to the English ones."""
    if ":" in target:
        return target
    parts = target.split("/")
    up = next((index for index, part in enumerate(parts) if part != ".."), len(parts))
    if up < len(parts) and parts[up] in TOP_FOLDERS:
        parts[up] = TOP_FOLDERS[parts[up]]
    if parts[-1] in CARDS.values():
        parts[-1] = CARD_FILE
    return "/".join(parts)


def modern_card(text: str) -> str:
    return LINK_TARGET.sub(lambda match: match[1] + modern_link(match[2]) + match[3], text)


def migrate_world(source: Path, target: Path) -> None:
    """Copy a world to target with the English names, through a temporary folder so that it appears whole."""
    building = target.with_name(f".{target.name}.migrating")
    rmtree(building, ignore_errors=True)
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(source).parts
        destination = building.joinpath(*modern_path(relative))
        destination.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".md" and relative[0] != "campagne":
            destination.write_text(modern_card(path.read_text(encoding="utf-8")), encoding="utf-8")
        else:
            copy2(path, destination)
    building.rename(target)


def migrate_worlds(root: Path) -> None:
    """Move every world still in mondi/, with the Italian names, to worlds/; mondi/ goes once empty."""
    legacy = root / LEGACY_WORLDS
    if not legacy.is_dir() or legacy.is_symlink():
        return
    for source in sorted(legacy.iterdir()):
        if not source.is_dir() or source.is_symlink():
            continue
        target = root / WORLDS / source.name
        if target.exists():
            logger.warning("Not migrating %s: %s already exists.", source, target)
            continue
        target.parent.mkdir(exist_ok=True)
        migrate_world(source, target)
        rmtree(source)
        logger.info("Migrated the world %s to %s.", source, target)
    if not any(legacy.iterdir()):
        legacy.rmdir()
