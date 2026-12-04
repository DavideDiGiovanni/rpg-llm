"""The older formats of the worlds, converted on disk at startup and on import.

The Italian layout of the folders, used before the English names; the Italian sections of the cards, which held
their data before it moved into a front matter; the player characters' cards in players/, before every character
could be played.
"""

import logging
import posixpath
import re
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from shutil import copy2, move, rmtree

from app.core.cards import (
    EVERYWHERE,
    FIRST_HEADING,
    FRONT_MATTER,
    Card,
    CardData,
    Fame,
    Relation,
    body_field,
    render_card,
    split_card,
)
from app.core.models import SLUG_PATTERN, CardSource
from app.core.names import name_key
from app.core.storage import (
    CAMPAIGNS,
    CARD_FILE,
    CHARACTERS,
    LOCATIONS,
    MARKDOWN_LINK,
    ORDER_FILE,
    WORLD_CARD,
    WORLDS,
    Project,
    write_atomically,
)
from app.i18n import Language, translate


LEGACY_WORLDS = "mondi"
# The player characters' cards before they joined the other characters.
LEGACY_PLAYERS = "players"
TOP_FOLDERS = {
    "lore.md": "world.md", "luoghi": LOCATIONS, "personaggi": CHARACTERS, "giocatori": LEGACY_PLAYERS,
    "mappe": "maps", "campagne": CAMPAIGNS,
}
# The old card file of each folder of cards.
CARDS = {LOCATIONS: "luogo.md", CHARACTERS: "character.md", LEGACY_PLAYERS: "player.md"}
CAMPAIGN_FILES = {
    "campagna.json": "campaign.json", "alias.json": "aliases.json", "stato.json": "world_state.json",
    "stato.md": "world_state.md", "scena.json": "scene.json", "scene": "scenes",
}
NPC_FILES = {"memorie.json": "memories.json", "memorie.md": "memories.md", "appunti.md": "notes.md"}
LINK_TARGET = re.compile(r"(\]\()([^)\s]+)(\))")
# The sections and labels of the cards that held their data before the front matter.
OLD_PUBLIC = "cosa si sa in giro"
OLD_RELATIONS = "rapporti"
OLD_CHARACTER = "carattere"
OLD_HOME = re.compile(r"^Vive a:[ \t]*(.*?)[ \t]*$", re.MULTILINE)
OLD_FAME = re.compile(r"^Noto a:[ \t]*(.*?)[ \t]*$", re.MULTILINE)
OLD_LABEL = re.compile(r"^(Debolezza|Modo di parlare):[ \t]*(.*)$", re.DOTALL)
OLD_EVERYWHERE = "ovunque"
WHOLE_LINK = re.compile(r"^\[([^\]\n]+)\]\(([^)\n]*)\)$")
# A relation toward a player character in a card's front matter, as the app wrote it.
PLAYER_RELATION = re.compile(r"^(\s*(?:-\s+)?)player:[ \t]*(\S+)[ \t]*$", re.MULTILINE)
# Where the cards are copied before their conversion, under the repository.
CARD_BACKUPS = Path(".local") / "migrations"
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


class OldCards:
    """Converts the cards of a world written with the Italian sections, naming its places and people by id."""

    def __init__(self, project: Project, world: str):
        self.project = project
        self.world = world
        self.folders = project.location_folders(CardSource(world))
        titles: dict[str, list[str]] = {}
        for entry in project.cast(CardSource(world)):
            titles.setdefault(name_key(entry.name), []).append(entry.id)
        # The card a name without a link belongs to, when only one card has that title.
        self.by_title = {key: cards[0] for key, cards in titles.items() if len(cards) == 1}

    def convert(self, path: Path, text: str) -> Card | None:
        """The card with its data in a front matter; None when it already has one or has no data to move."""
        if FRONT_MATTER.match(text):
            return None
        title, intro, sections = split_card(text)
        data = CardData()
        kept: list[tuple[str, str]] = []
        for heading, section in sections:
            match name_key(heading):
                case "cosa si sa in giro":
                    leftover = self.read_public(path, section, data)
                case "rapporti":
                    leftover = self.read_relations(path, section, data)
                case "carattere":
                    leftover = self.read_character(section, data)
                case _:
                    leftover = section
            if leftover:
                kept.append((heading, leftover))
        if data == CardData():
            return None
        blocks = [f"# {title}" if title else "", intro, *(f"## {heading}\n\n{section}" for heading, section in kept)]
        return Card(data=data, body="\n\n".join(block for block in blocks if block))

    def read_public(self, path: Path, section: str, data: CardData) -> str:
        """«Vive a», the text said there, then a «Noto a» line before each other area; returns the text without a place."""
        homes = OLD_HOME.findall(section)
        data.home = self.place(path, homes[0]) if homes else None
        lead, *parts = OLD_FAME.split(OLD_HOME.sub("", section))
        leftover = ""
        if lead.strip() and data.home:
            data.reputation.append(Fame(place=data.home, text=lead.strip()))
        elif lead.strip():
            leftover = lead.strip()
        for value, entry in zip(parts[::2], parts[1::2]):
            if entry.strip():
                place = EVERYWHERE if name_key(value) == OLD_EVERYWHERE else self.place(path, value)
                data.reputation.append(Fame(place=place, text=entry.strip()))
        return leftover

    def read_relations(self, path: Path, section: str, data: CardData) -> str:
        """The lines «- Name[ e Name], bond: feeling»; returns the other lines."""
        leftover = []
        for raw in section.splitlines():
            line = raw.strip()
            if not line.startswith("- "):
                if line:
                    leftover.append(line)
                continue
            head, _colon, feeling = line[2:].partition(":")
            who, _comma, bond = head.partition(",")
            for name in re.split(r"\s+e\s+", who):
                if name.strip():
                    person = self.person(path, name.strip())
                    data.relations.append(Relation(**person, bond=bond.strip(), feeling=feeling.strip()))
        return "\n".join(leftover)

    @staticmethod
    def read_character(section: str, data: CardData) -> str:
        """The «Debolezza» and «Modo di parlare» paragraphs; returns the others."""
        kept = []
        for paragraph in (block.strip() for block in re.split(r"\n\s*\n", section)):
            if labeled := OLD_LABEL.match(paragraph):
                setattr(data, "weakness" if labeled[1] == "Debolezza" else "speech", " ".join(labeled[2].split()))
            elif paragraph:
                kept.append(paragraph)
        return "\n\n".join(kept)

    def place(self, path: Path, value: str) -> str:
        """The location a line names, by a link relative to the card, its id or its name; else the name as written."""
        name = MARKDOWN_LINK.sub(r"\1", value)
        if link := WHOLE_LINK.match(value):
            target = (path.parent / link[2]).resolve()
            if target.suffix == ".md":
                target = target.parent
            directory = self.project.location_dir(CardSource(self.world)).resolve()
            if target.is_relative_to(directory):
                value = target.relative_to(directory).as_posix()
        for folder in self.folders:
            if value == folder.id or name_key(name) == name_key(folder.name):
                return folder.id
        return name

    def person(self, path: Path, value: str) -> dict[str, str]:
        """The person a relation names: a card by its link or by a title no other card has, else the name."""
        name = MARKDOWN_LINK.sub(r"\1", value)
        card = self.by_title.get(name_key(name))
        if link := WHOLE_LINK.match(value):
            base = posixpath.join(path.parent.parent.name, path.parent.name)
            parts = posixpath.normpath(posixpath.join(base, link[2])).split("/")
            if (len(parts) == 3 and parts[0] in (CHARACTERS, LEGACY_PLAYERS) and parts[2] == CARD_FILE
                    and re.fullmatch(SLUG_PATTERN, parts[1])):
                card = parts[1]
        return {"name": name} if card is None else {"character": card}


def migrate_world_cards(project: Project, world: str, backup: Path | None = None) -> None:
    """Move the data of the world's cards still in the Italian sections into their front matter.

    With backup, each card is first copied there, under the world's name.
    """
    old = OldCards(project, world)
    for path in sorted(project.cast_dir(CardSource(world)).glob(f"*/{CARD_FILE}")):
        try:
            card = old.convert(path, path.read_text(encoding="utf-8"))
        except UnicodeDecodeError:
            logger.warning("Not converting %s: it is not UTF-8.", path)
            continue
        if card is None:
            continue
        if backup is not None:
            copy = backup / world / CHARACTERS / path.parent.name / CARD_FILE
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy2(path, copy)
        write_atomically(project.root, path, render_card(card).encode())
        logger.info("Moved the data of %s into its front matter.", path)


def migrate_card_data(project: Project) -> None:
    """Convert the cards of every world, keeping a copy of each converted card in .local/migrations/."""
    backup = project.root / CARD_BACKUPS / datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    for world_card in sorted(project.worlds_dir.glob(f"*/{WORLD_CARD}")):
        migrate_world_cards(project, world_card.parent.name, backup)


def free_id(folder: Path, slug: str) -> str:
    """The slug, or the first slug-2, slug-3… that names no entry of the folder."""
    candidate, number = slug, 1
    while (folder / candidate).exists():
        number += 1
        candidate = f"{slug}-{number}"
    return candidate


def characters_front_matter(front_matter: str, moved: dict[str, str]) -> str:
    """The front matter with each relation toward a player character naming the character with its new id."""
    return PLAYER_RELATION.sub(lambda found: f"{found[1]}character: {moved.get(found[2], found[2])}", front_matter)


def observable_card(text: str, heading: str) -> str:
    """A player card, which held only what others observe, with its text under the appearance heading of a
    character's card; unchanged when it already has one."""
    match = FRONT_MATTER.match(text)
    start = match.end() if match else 0
    title = FIRST_HEADING.search(text, start)
    _, intro, sections = split_card(text[start:])
    if title is None or not intro or any(body_field(name) == "appearance" for name, _text in sections):
        return text
    return f"{text[:title.end()].rstrip()}\n\n## {heading}\n\n{text[title.end():].lstrip()}"


def migrate_player_cards(project: Project, language: Language) -> None:
    """Move the player characters' cards of every world into characters/, with their images.

    A card whose id another character already has takes a free one; its text goes under the appearance heading in
    the language. The relations toward them, written with player in the front matter of the world's cards, name
    them as characters. The campaigns are not converted.
    """
    for players in sorted(project.worlds_dir.glob(f"*/{LEGACY_PLAYERS}")):
        if not players.is_dir() or players.is_symlink():
            continue
        characters = players.with_name(CHARACTERS)
        characters.mkdir(exist_ok=True)
        moved: dict[str, str] = {}
        for folder in sorted(players.iterdir()):
            if not folder.is_dir() or folder.is_symlink():
                continue
            slug = free_id(characters, folder.name)
            move(folder, characters / slug)
            moved[folder.name] = slug
            card = characters / slug / CARD_FILE
            if card.is_file():
                text = card.read_text(encoding="utf-8")
                observable = observable_card(text, translate(language, "card.appearance"))
                if observable != text:
                    write_atomically(project.root, card, observable.encode())
            logger.info("Moved the player card %s to %s.", folder, characters / slug)
        (players / ORDER_FILE).unlink(missing_ok=True)
        for path in sorted(characters.glob(f"*/{CARD_FILE}")):
            text = path.read_text(encoding="utf-8")
            match = FRONT_MATTER.match(text)
            if match is None:
                continue
            data = characters_front_matter(match[0], moved)
            if data != match[0]:
                write_atomically(project.root, path, (data + text[match.end():]).encode())
        if any(players.iterdir()):
            logger.warning("Not removing %s: it still holds files.", players)
        else:
            players.rmdir()
