import logging
import os
import re
from collections.abc import Callable, Collection
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal, TypeVar
from unicodedata import normalize
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from app.core.cards import (
    FIRST_HEADING,
    Card,
    CardData,
    Fame,
    Relation,
    body_field,
    parse_card,
    split_card,
    without_front_matter,
)
from app.core.models import (
    LOCATION_ID_PATTERN,
    PLAYER_SEAT,
    SLUG_PATTERN,
    Campaign,
    CampaignRequest,
    CardSource,
    CharacterNotes,
    LibraryEntry,
    LocationEntry,
    LocationFolder,
    LocationId,
    LocationLabel,
    Message,
    MissingFile,
    ProjectDataError,
    SceneClosed,
    SceneSelection,
    SceneStillOpen,
    Session,
    SessionSummary,
    Slug,
    StoryDateTaken,
    TimeAdvance,
    Verbosity,
    WorldEntry,
    check_scene_size,
)
from app.core.names import name_key
from app.core.prompts import prompt_rules, prompt_text
from app.core.story_time import StoryDate
from app.i18n import DEFAULT_LANGUAGE, AppError, Language, story_date_text, translate, weather_text


MARKDOWN_LINK = re.compile(r"\[([^\]\n]+)\]\([^)\n]*\)")
HEADING_MARKS = re.compile(r"^#{1,6}(?=[ \t])", re.MULTILINE)
WORLDS = "worlds"
WORLD_CARD = "world.md"
# The card of a character, a player character or a location: its kind comes from the folder it is in.
CARD_FILE = "card.md"
# The people of a world: the NPCs and the player characters, each kind in the folder of the same name.
CastKind = Literal["characters", "players"]
CAST: tuple[CastKind, ...] = ("characters", "players")
LOCATIONS = "locations"
CAMPAIGNS = "campaigns"
SCENES = "scenes"
# The player's own notes on an NPC in a campaign.
NPC_NOTES = "notes.md"
LOCATION_OPENING = "opening.md"
# The folder of an NPC's, a player character's or a location's images: never the id of a location inside it.
GALLERY_FOLDER = "images"
CAMPAIGN_FILE = "campaign.json"
# The order chosen by the player for the entries of a folder, as a list of their ids.
ORDER_FILE = "order.json"
logger = logging.getLogger(__name__)
ORDER_ADAPTER = TypeAdapter(list[str])


Entry = TypeVar("Entry", bound=LibraryEntry)


def demote_headings(markdown: str, levels: int) -> str:
    """Move every Markdown heading down by the given number of levels, up to the sixth."""
    return HEADING_MARKS.sub(lambda marks: "#" * min(6, len(marks[0]) + levels), markdown)


def without_title(card: str) -> str:
    return FIRST_HEADING.sub("", card, count=1).strip()


def intro(body: str) -> str:
    """The first paragraph of a card after its title."""
    blocks = [block.strip() for block in re.split(r"\n\s*\n", body)]
    return next((block for block in blocks if block and not block.startswith("#")), "")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError as error:
        raise MissingFile("error.storage.missing_file", path=f"{path.parent.name}/{path.name}") from error
    except UnicodeDecodeError as error:
        raise ProjectDataError("error.storage.not_utf8", path=f"{path.parent.name}/{path.name}") from error


def is_location_id(location: str) -> bool:
    return re.fullmatch(LOCATION_ID_PATTERN, location) is not None and GALLERY_FOLDER not in location.split("/")


def slugify(name: str) -> str:
    ascii_name = normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.casefold()).strip("-")


def write_atomically(project_root: Path, destination: Path, data: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_dir = project_root / ".local" / "writes"
    temporary_dir.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=temporary_dir, delete=False)  # noqa: SIM115
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


class Project:
    """The game files: the configuration in config/ and the worlds, with everything played in them, in worlds/."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.config_dir = self.root / "config"
        self.settings_path = self.config_dir / "settings.json"
        self.worlds_dir = self.root / WORLDS

    def entries(self, directory: Path, card: str) -> list[LibraryEntry]:
        """The entries of a folder in the saved order; those missing from it follow, by name."""
        found = [
            LibraryEntry(id=path.parent.name, name=self.display_name(path))
            for path in directory.glob(f"*/{card}")
            if re.fullmatch(SLUG_PATTERN, path.parent.name) and path.is_file()
        ]
        return self._ordered_entries(directory, found)

    def _ordered_entries(self, directory: Path, entries: list[Entry]) -> list[Entry]:
        rank = {slug: index for index, slug in enumerate(self.read_order(directory))}
        return sorted(entries, key=lambda entry: (rank.get(entry.id, len(rank)), entry.name.casefold(), entry.id))

    def read_order(self, directory: Path) -> list[str]:
        try:
            return ORDER_ADAPTER.validate_json((directory / ORDER_FILE).read_bytes())
        except FileNotFoundError:
            return []
        except ValidationError:
            logger.warning("Ignoring the unreadable order in %s.", directory / ORDER_FILE)
            return []

    def save_order(self, directory: Path, card: str, ids: list[str]) -> list[LibraryEntry]:
        """Save a new order of all the entries of a folder."""
        return self._save_entry_order(directory, self.entries(directory, card), ids)

    def _save_entry_order(self, directory: Path, entries: list[Entry], ids: list[str]) -> list[Entry]:
        known = {entry.id: entry for entry in entries}
        if sorted(ids) != sorted(known):
            raise ProjectDataError("error.order.invalid")
        write_atomically(self.root, directory / ORDER_FILE, ORDER_ADAPTER.dump_json(ids, indent=2) + b"\n")
        return [known[entry_id] for entry_id in ids]

    def worlds(self) -> list[WorldEntry]:
        return [
            WorldEntry(
                **world.model_dump(),
                locations=self.locations(world.id),
                characters=self.cast(CardSource(world.id), "characters"),
                players=self.cast(CardSource(world.id), "players"),
            )
            for world in self.entries(self.worlds_dir, WORLD_CARD)
        ]

    def display_name(self, path: Path) -> str:
        heading = FIRST_HEADING.search(without_front_matter(read_text(path)))
        return heading[1].strip() if heading else path.parent.name

    def world_card(self, world: Slug) -> str:
        return read_text(self.worlds_dir / world / WORLD_CARD)

    def cast_dir(self, source: CardSource, kind: CastKind) -> Path:
        if source.campaign is None:
            return self.worlds_dir / source.world / kind
        return self.campaign_dir(source.world, source.campaign) / kind

    def card_path(self, source: CardSource, kind: CastKind, slug: Slug) -> Path:
        """The card in the source; a campaign without its own card of a player character reads the world's."""
        path = self.cast_dir(source, kind) / slug / CARD_FILE
        if kind == "players" and source.campaign is not None and not path.is_file():
            return self.card_path(CardSource(source.world), kind, slug)
        return path

    def cast(self, source: CardSource, kind: CastKind) -> list[LibraryEntry]:
        entries = self.entries(self.cast_dir(source, kind), CARD_FILE)
        if kind == "players" and source.campaign is not None:
            world_dir = self.cast_dir(CardSource(source.world), kind)
            own = {entry.id for entry in entries}
            world = [entry for entry in self.entries(world_dir, CARD_FILE) if entry.id not in own]
            return self._ordered_entries(world_dir, [*world, *entries])
        return entries

    def copy_world_cards(self, campaign: Campaign) -> list[Slug]:
        """Copy into the campaign the world's NPC cards it has no card for, and the world's order of them when
        the campaign has none. Return the ids of the cards copied."""
        world_dir = self.cast_dir(CardSource(campaign.world), "characters")
        campaign_dir = self.cast_dir(campaign.cards, "characters")
        copied = []
        for path in sorted(world_dir.glob(f"*/{CARD_FILE}")):
            target = campaign_dir / path.parent.name / CARD_FILE
            if re.fullmatch(SLUG_PATTERN, path.parent.name) and path.is_file() and not target.exists():
                write_atomically(self.root, target, path.read_bytes())
                copied.append(path.parent.name)
        order = world_dir / ORDER_FILE
        if order.is_file() and not (campaign_dir / ORDER_FILE).exists():
            write_atomically(self.root, campaign_dir / ORDER_FILE, order.read_bytes())
        if copied:
            logger.info("Copied the world cards %s into campaign %s.", ", ".join(copied), campaign.id)
        return copied

    def campaign_cast(self, campaign: Campaign) -> list[LibraryEntry]:
        """The campaign's NPCs, after copying those the world added since it last read them."""
        self.copy_world_cards(campaign)
        return self.cast(campaign.cards, "characters")

    def read_card(self, source: CardSource, kind: CastKind, slug: Slug) -> Card:
        return parse_card(read_text(self.card_path(source, kind, slug)), f"{kind}/{slug}/{CARD_FILE}")

    def card_data(self, source: CardSource, kind: CastKind, slug: Slug) -> CardData:
        """The data of an NPC's or a player character's card, empty when the card does not exist."""
        path = self.card_path(source, kind, slug)
        return self.read_card(source, kind, slug).data if path.is_file() else CardData()

    def card_body(self, source: CardSource, kind: CastKind, slug: Slug) -> str:
        """The card's Markdown from its title, with each link reduced to its text: models need the names."""
        return MARKDOWN_LINK.sub(r"\1", self.read_card(source, kind, slug).body)

    def card(self, source: CardSource, kind: CastKind, slug: Slug, language: Language) -> str:
        """The whole card as text, its data written with labels in the language for the models and the page."""
        card = self.read_card(source, kind, slug)
        return "\n\n".join(
            block for block in (MARKDOWN_LINK.sub(r"\1", card.body), self.data_text(source, card.data, language)) if block
        )

    def data_text(self, source: CardSource, data: CardData, language: Language) -> str:
        world = source.world
        blocks = [
            f"{translate(language, key)}: {value}"
            for key, value in (
                ("card.strengths", data.strengths), ("card.weakness", data.weakness), ("card.speech", data.speech),
            ) if value
        ]
        public = [f"{translate(language, 'card.home')}: {self.place_name(world, data.home)}"] if data.home else []
        if data.reputation:
            public.append(self.fame_text(world, data.reputation, language))
        if public:
            blocks.append("\n\n".join([f"## {translate(language, 'card.public')}", *public]))
        if data.inner_life:
            blocks.append(self.inner_life_text(data, language))
        lines = [f"- {self.relation_line(source, relation)}" for relation in data.relations]
        if lines:
            blocks.append("\n\n".join([f"## {translate(language, 'card.relations')}", "\n".join(lines)]))
        return "\n\n".join(blocks)

    @staticmethod
    def inner_life_text(data: CardData, language: Language) -> str:
        """The NPC's ambition, short-term goals, fears and commitments, under one heading."""
        lines = [f"## {translate(language, 'card.inner_life')}"]
        if data.ambition:
            lines.append(f"{translate(language, 'card.ambition')}: {data.ambition}")
        for key, items in (("card.goals", data.goals), ("card.commitments", data.commitments)):
            if items:
                lines.append("\n".join([f"{translate(language, key)}:", *(f"- {item}" for item in items)]))
        if data.fears:
            lines.append(f"{translate(language, 'card.fears')}: {data.fears}")
        return "\n\n".join(lines)

    def relation_line(self, source: CardSource, relation: Relation) -> str:
        """A relation as text: «Name, bond: feeling»."""
        bond = f", {relation.bond}" if relation.bond else ""
        return f"{self.person_name(source, relation)}{bond}" + (f": {relation.feeling}" if relation.feeling else "")

    def person_name(self, source: CardSource, relation: Relation) -> str:
        """The name of the person of a relation: the title of its card, or the name the card writes."""
        if relation.card is None:
            return relation.name
        path = self.card_path(source, *relation.card)
        return self.display_name(path) if path.is_file() else relation.card[1]

    def place_name(self, world: Slug, place: str) -> str:
        """The name of a location by its id; a place that is no location id stays as the card writes it."""
        return self.location_name(world, place) if is_location_id(place) else place

    def fame_text(self, world: Slug, fame: list[Fame], language: Language) -> str:
        """What is said of a character, one paragraph per area, without links."""
        paragraphs = []
        for entry in fame:
            if entry.everywhere:
                where = translate(language, "card.everywhere")
            else:
                where = translate(language, "card.known_in", place=self.place_name(world, entry.place))
            paragraphs.append(f"{where}: {MARKDOWN_LINK.sub(r'\1', entry.text)}")
        return "\n\n".join(paragraphs)

    def portrait(self, session: SessionSummary, kind: CastKind, slug: Slug, language: Language) -> str:
        """What the narrator knows of a character who plays their own turns: who they are, their appearance,
        strengths and weaknesses, and what is said of them where the scene is. Personality, speech and relations stay
        their own."""
        card = self.read_card(session.cards, kind, slug)
        title, intro, sections = split_card(MARKDOWN_LINK.sub(r"\1", card.body))
        blocks = [f"# {title or slug}", intro]
        blocks += [f"## {heading}\n\n{text}" for heading, text in sections if text and body_field(heading) == "appearance"]
        data = card.data
        blocks += [
            f"{translate(language, key)}: {value}"
            for key, value in (("card.strengths", data.strengths), ("card.weakness", data.weakness)) if value
        ]
        local = [entry for entry in data.reputation if entry.everywhere or self.scene_inside(session, entry.place)]
        if local:
            blocks.append(self.fame_text(session.world, local, language))
        return "\n\n".join(block for block in blocks if block)

    def appearance(self, session: SessionSummary, kind: CastKind, slug: Slug) -> str:
        """What anyone can see of a character: the appearance sections of their card. A player card without one is
        all observable details."""
        card = self.read_card(session.cards, kind, slug)
        _, intro, sections = split_card(MARKDOWN_LINK.sub(r"\1", card.body))
        looks = [text for heading, text in sections if text and body_field(heading) == "appearance"]
        if not looks and kind == "players":
            return intro
        return "\n\n".join(looks)

    @staticmethod
    def scene_inside(session: SessionSummary, area: str) -> bool:
        """Whether the scene's location is the area or a location inside it; a temporary scene is in no area."""
        location = session.location if session.custom_location is None else None
        return location is not None and (location == area or location.startswith(f"{area}/"))

    def npc_name(self, session: SessionSummary, character: Slug | None = None) -> str:
        character = character or session.character
        if character is None:
            raise AppError("error.scene.no_character", status_code=404)
        return self.display_name(self.card_path(session.cards, "characters", character))

    def player_name(self, session: SessionSummary) -> str:
        card = self.card_path(session.cards, "players", session.player)
        return self.display_name(card) if card.is_file() else session.player

    def scene_authors(self, session: SessionSummary) -> dict[str, str] | None:
        """In a scene in turns, the name of each NPC of the scene and of the player character, by seat."""
        if session.mode != "turns":
            return None
        names = {character: self.npc_name(session, character) for character in session.characters}
        return {**names, PLAYER_SEAT: self.player_name(session)}

    def create_cast_card(self, source: CardSource, kind: CastKind, markdown: str) -> LibraryEntry:
        """Write a new card in the source; a campaign's card takes no id that a world card already has."""
        self.world_card(source.world)
        if source.campaign is not None:
            name, slug = self.card_name(markdown, CARD_FILE)
            if self.card_path(CardSource(source.world), kind, slug).exists():
                raise AppError("error.card.exists", status_code=409, name=name)
        return self.create_card(self.cast_dir(source, kind), CARD_FILE, markdown)

    def location_dir(self, world: Slug) -> Path:
        return self.worlds_dir / world / LOCATIONS

    def location_folders(self, world: Slug) -> list[LocationFolder]:
        self.world_card(world)
        directory = self.location_dir(world)
        if not directory.is_dir() or directory.resolve() != directory:
            return []
        folders = []
        for path in directory.rglob("*"):
            location = path.relative_to(directory).as_posix()
            if not is_location_id(location) or not path.is_dir() or path.resolve() != path:
                continue
            card = self._location_file(world, location, CARD_FILE)
            folders.append(LocationFolder(
                id=location, name=self.display_name(card) if card is not None else self._location_folder_name(location),
                selectable=self._location_file(world, location, LOCATION_OPENING) is not None,
                has_description=card is not None,
            ))
        return sorted(folders, key=lambda folder: (folder.id.casefold(), folder.id))

    def locations(self, world: Slug) -> list[LocationEntry]:
        directory = self.location_dir(world)
        locations = {
            path.parent.relative_to(directory).as_posix()
            for filename in (CARD_FILE, LOCATION_OPENING)
            for path in directory.rglob(filename)
        }
        entries = []
        for location in locations:
            try:
                entries.append(self.location_entry(world, location))
            except MissingFile:
                continue
        return self._ordered_entries(directory, entries)

    def save_location_order(self, world: Slug, ids: list[LocationId]) -> list[LocationEntry]:
        return self._save_entry_order(self.location_dir(world), self.locations(world), ids)

    def _location_file(self, world: Slug, location: LocationId, filename: str) -> Path | None:
        directory = self.location_dir(world)
        path = directory / location / filename
        if (
            is_location_id(location)
            and path.is_file()
            and path.resolve().is_relative_to(directory.resolve())
        ):
            return path
        return None

    def location_folder(self, world: Slug, location: LocationId) -> Path | None:
        """The folder of a location with a card or an opening, None for any other id."""
        files = (self._location_file(world, location, filename) for filename in (CARD_FILE, LOCATION_OPENING))
        path = next((path for path in files if path is not None), None)
        return path.parent if path is not None else None

    @staticmethod
    def _location_folder_name(location: LocationId) -> str:
        folder = Path(location).name
        name = re.sub(r"[-_]+", " ", folder).strip() or folder
        return name[:1].upper() + name[1:]

    def location_entry(self, world: Slug, location: LocationId) -> LocationEntry:
        card = self._location_file(world, location, CARD_FILE)
        selectable = self._location_file(world, location, LOCATION_OPENING) is not None
        if card is None and not selectable:
            raise MissingFile("error.storage.missing_file", path=f"{location}/{CARD_FILE}")
        name = self.display_name(card) if card is not None else self._location_folder_name(location)
        return LocationEntry(id=location, name=name, selectable=selectable)

    def location_card(self, world: Slug, location: LocationId) -> str:
        path = self._location_file(world, location, CARD_FILE)
        return read_text(path) if path is not None else ""

    def location_name(self, world: Slug, location: LocationId) -> str:
        path = self._location_file(world, location, CARD_FILE)
        return self.display_name(path) if path is not None else self._location_folder_name(location)

    def location_opening(self, world: Slug, location: LocationId) -> str | None:
        path = self._location_file(world, location, LOCATION_OPENING)
        return read_text(path) if path is not None else None

    def location_ancestors(self, world: Slug, location: LocationId) -> list[LocationLabel]:
        ancestors = []
        for path in reversed(Path(location).parents[:-1]):
            parent = path.as_posix()
            ancestors.append(LocationLabel(id=parent, name=self.location_name(world, parent)))
        return ancestors

    def location_names(self, world: Slug, location: LocationId) -> list[str]:
        """The location's name followed by those of the locations containing it, innermost first."""
        ancestors = reversed(self.location_ancestors(world, location))
        return [self.location_name(world, location), *(ancestor.name for ancestor in ancestors)]

    def location_context(self, world: Slug, location: LocationId, language: Language) -> str:
        """The card under the scene heading, with its placement and the cards of the locations containing it."""
        card = demote_headings(self.location_card(world, location) or f"# {self._location_folder_name(location)}", 1)
        names = self.location_names(world, location)
        if len(names) == 1:
            return card
        sections = [prompt_text("location.placement", language, names=" › ".join(names)), card]
        parent_cards = [
            demote_headings(description, 2) for ancestor in self.location_ancestors(world, location)
            if (description := self.location_card(world, ancestor.id))
        ]
        if parent_cards:
            sections += [prompt_text("location.containing", language), *parent_cards]
        return "\n\n".join(sections)

    @staticmethod
    def card_name(markdown: str, card: str) -> tuple[str, Slug]:
        """The name of a new card from its first heading, and the id of its folder."""
        heading = FIRST_HEADING.search(without_front_matter(markdown))
        if not heading:
            raise ProjectDataError("error.card.missing_title")
        name = heading[1].strip()
        slug = slugify(name)
        if not slug:
            raise ProjectDataError("error.card.invalid_name")
        if slug == GALLERY_FOLDER and card == CARD_FILE:
            raise ProjectDataError("error.card.reserved_name", name=name)
        return name, slug

    def create_card(self, directory: Path, card: str, markdown: str, extra: dict[str, str] | None = None) -> LibraryEntry:
        """Add a card in a new folder named after its first heading, with optional extra files."""
        name, slug = self.card_name(markdown, card)
        folder = directory / slug
        try:
            folder.mkdir(parents=True)
        except FileExistsError as error:
            raise AppError("error.card.exists", status_code=409, name=name) from error
        write_atomically(self.root, folder / card, f"{markdown}\n".encode())
        for filename, text in (extra or {}).items():
            write_atomically(self.root, folder / filename, f"{text}\n".encode() if text else b"")
        return LibraryEntry(id=slug, name=name)

    def create_location(
        self, world: Slug, parent: LocationId | None, markdown: str, opening: str | None,
    ) -> LocationEntry:
        """Create a location in a new folder inside parent, playable when it has an opening."""
        self.world_card(world)
        directory = self.location_dir(world)
        if directory.resolve() != directory:
            raise MissingFile("error.storage.missing_file", path=f"{LOCATIONS}/")
        if parent is not None:
            directory /= parent
            # Only real folders, without following directory links.
            if not is_location_id(parent) or not directory.is_dir() or directory.resolve() != directory:
                raise MissingFile("error.storage.missing_file", path=f"{LOCATIONS}/{parent}/")
        entry = self.create_card(directory, CARD_FILE, markdown, None if opening is None else {LOCATION_OPENING: opening})
        location = f"{parent}/{entry.id}" if parent is not None else entry.id
        return LocationEntry(id=location, name=entry.name, selectable=opening is not None)

    def campaigns(self) -> list[Campaign]:
        campaigns = []
        for path in self.worlds_dir.glob(f"*/{CAMPAIGNS}/*/{CAMPAIGN_FILE}"):
            try:
                campaigns.append(self.campaign(path.parent.name))
            except (OSError, ProjectDataError) as error:
                logger.warning("Could not read campaign %s. %s", path.parent.name, error)
        return sorted(campaigns, key=lambda campaign: campaign.created_at)

    def campaign(self, campaign_id: Slug) -> Campaign:
        paths = list(self.worlds_dir.glob(f"*/{CAMPAIGNS}/{campaign_id}/{CAMPAIGN_FILE}"))
        if len(paths) != 1:
            raise MissingFile("error.campaign.not_found")
        try:
            campaign = Campaign.model_validate_json(read_text(paths[0]))
        except ValidationError as error:
            raise ProjectDataError("error.campaign.unreadable", campaign=campaign_id) from error
        if campaign.id != campaign_id or campaign.world != paths[0].parents[2].name:
            raise ProjectDataError("error.campaign.inconsistent", campaign=campaign_id)
        return campaign

    def check_campaign_name(self, world: Slug, name: str, campaign_id: Slug | None = None) -> None:
        """Refuse a name that another campaign of the world already has."""
        if any(
            campaign.world == world and campaign.id != campaign_id and name_key(campaign.name) == name_key(name)
            for campaign in self.campaigns()
        ):
            raise AppError("error.campaign.name_taken", status_code=409, name=name)

    def create_campaign(self, request: CampaignRequest) -> Campaign:
        self.world_card(request.world)
        self.read_card(CardSource(request.world), "players", request.player)
        self.check_campaign_name(request.world, request.name)
        campaign_id = uuid4().hex
        campaign = Campaign(
            **request.model_dump(), id=campaign_id, created_at=datetime.now(UTC),
            date=StoryDate(season=request.start_season), weather_seed=campaign_id,
        )
        self.copy_world_cards(campaign)
        self.save_campaign(campaign)
        return campaign

    def campaign_dir(self, world: Slug, campaign: Slug) -> Path:
        return self.worlds_dir / world / CAMPAIGNS / campaign

    def save_campaign(self, campaign: Campaign) -> None:
        path = self.campaign_dir(campaign.world, campaign.id) / CAMPAIGN_FILE
        write_atomically(self.root, path, campaign.model_dump_json(indent=2).encode("utf-8") + b"\n")

    def end_scene(
        self, session_id: Slug, advance: TimeAdvance, before_closing: Callable[[], None] | None = None,
    ) -> tuple[Session, Campaign]:
        """Close the scene for good and move the campaign date forward.

        before_closing runs once the time advance is valid, while scene and campaign are still unchanged.
        """
        session = self.read(session_id)
        if session.closed:
            raise SceneClosed("error.scene.already_closed")
        campaign = self.campaign(session.campaign)
        campaign.date = advance.apply(campaign.date)
        if before_closing:
            before_closing()
        self.close_scene(session)
        self.save_campaign(campaign)
        return session, campaign

    def close_scene(self, session: Session) -> None:
        """Make the scene read-only after all the other end-of-scene work has succeeded."""
        session.closed = True
        session.updated_at = datetime.now(UTC)
        self.save(session)

    def npc_campaign_dir(self, session: SessionSummary, character: Slug | None = None) -> Path:
        """Folder with what the NPC knows in the session's campaign."""
        character = character or session.character
        if character is None:
            raise AppError("error.scene.no_character", status_code=404)
        return self.campaign_dir(session.world, session.campaign) / "characters" / character

    def npc_notes(self, session: SessionSummary, character: Slug | None = None) -> str | None:
        try:
            return read_text(self.npc_campaign_dir(session, character) / NPC_NOTES) or None
        except FileNotFoundError:
            return None

    def character_notes(self, session: Session, character: Slug | None, language: Language) -> CharacterNotes:
        character = self.npc_campaign_dir(session, character).name
        sheet = self.card(session.cards, "characters", character, language)
        return CharacterNotes(sheet=without_title(sheet), memories=self.npc_notes(session, character))

    def template_path(self, name: Literal["world", "location", "opening", "character", "player"], language: Language) -> Path:
        return self.config_dir / "templates" / language / f"{name}.md"

    def scene_location_name(self, session: SessionSummary) -> str:
        if session.custom_location is not None:
            return session.custom_location.name
        assert session.location is not None
        return self.location_name(session.world, session.location)

    def scene_location_names(self, session: SessionSummary) -> list[str]:
        """The scene's location name followed by those of the locations containing it, innermost first."""
        if session.custom_location is not None:
            return [session.custom_location.name]
        assert session.location is not None
        return self.location_names(session.world, session.location)

    def prompt(
        self, session: Session, language: Language = DEFAULT_LANGUAGE, *, verbosity: Verbosity = "balanced",
        entering: Collection[Slug] = (), leaving: Collection[Slug] = (),
    ) -> str:
        """The narrator's prompt. In a scene in turns the player character is one of the characters who play their
        own turns, and the narrator knows each of them only by a short portrait."""
        text = partial(prompt_text, language=language)
        turns = session.mode == "turns"
        length = text(f"length.{'narrator_turns' if turns else 'narrator'}.{verbosity}")
        sections = [prompt_rules("roleplay_turns" if turns else "roleplay", language, length=length),
                    *self.setting_sections(session, language)]
        if direction := self.campaign(session.campaign).direction:
            sections.append(f"{text('turns.direction_heading' if turns else 'narrator.direction')}\n\n{direction}")
        present = [
            character for character in session.characters
            if character not in session.character_exits or character in leaving
        ]
        if turns:
            heading = text("turns.characters")
        else:
            heading = text("narrator.main_npc" if len(present) == 1 else "narrator.scene_npcs")
        presence = []
        if turns and session.player_in_scene:
            sections.append(f"{heading}\n{self.portrait(session, 'players', session.player, language)}")
            presence.append(self.presence_line(session, self.player_name(session), session.player_start, language))
        for character in session.characters:
            if turns:
                sheet = self.portrait(session, "characters", character, language)
            else:
                sheet = self.card(session.cards, "characters", character, language)
            name = FIRST_HEADING.search(sheet)
            name = name[1].strip() if name else character
            if character not in present:
                exit_at = session.character_exits[character]
                excerpt = " ".join(session.messages[exit_at - 1].content.split())[:240]
                presence.append(text("presence.left", name=name, message=exit_at, excerpt=excerpt))
                continue
            sections.append(f"{heading}\n{sheet}")
            if character in leaving:
                presence.append(text("presence.leaving", name=name))
            elif character in entering and session.character_starts[character] >= len(session.messages):
                presence.append(text("presence.entering", name=name))
            else:
                presence.append(self.presence_line(session, name, session.character_starts[character], language))
        if presence:
            sections.append("\n".join([text("presence.rules"), *presence]))
        else:
            sections.append(text("presence.none"))
        cast = self.cast(session.cards, "characters")
        absent = [entry.name for entry in cast if entry.id not in session.characters]
        if turns:
            if not session.player_in_scene:
                absent.insert(0, self.player_name(session))
            if absent:
                sections.append(text("turns.absent", names=", ".join(absent)))
        else:
            if absent:
                sections.append(text("narrator.absent", names=", ".join(absent)))
            sections.extend(self.player_sections(session, language))
        if moment := self.moment_section(session, language):
            sections.append(moment)
        return "\n\n".join(sections)

    @staticmethod
    def presence_line(session: Session, name: str, start: int, language: Language) -> str:
        """From which message a character present is in the scene."""
        if start == 0:
            return prompt_text("presence.from_start", language, name=name)
        if start < len(session.messages):
            excerpt = " ".join(session.messages[start].content.split())[:240]
            return prompt_text("presence.from_message", language, name=name, message=start + 1, excerpt=excerpt)
        if start == len(session.messages):
            return prompt_text("presence.heard_player", language, name=name)
        return prompt_text("presence.from_reply", language, name=name)

    def setting_sections(self, session: Session, language: Language) -> list[str]:
        """The world lore and the scene's location, as the prompts of a scene receive them."""
        world = self.world_card(session.world)
        if session.custom_location is not None:
            custom = session.custom_location
            location = f"## {custom.name}\n\n{custom.introduction}"
        else:
            assert session.location is not None
            location = self.location_context(session.world, session.location, language)
        text = partial(prompt_text, language=language)
        return [f"{text('setting.world')}\n{world}", f"{text('setting.location')}\n{location}"]

    def player_sections(self, session: Session, language: Language) -> list[str]:
        """The player character's observable details and what is said of them, as a Narrator scene receives them."""
        # The title is library metadata, which may identify an otherwise unknown player.
        player = without_title(self.card_body(session.cards, "players", session.player))
        text = partial(prompt_text, language=language)
        sections = [f"{text('player.details')}\n{player}"]
        if fame := self.card_data(session.cards, "players", session.player).reputation:
            sections.append(f"{text('player.reputation')}\n\n{self.fame_text(session.world, fame, language)}")
        return sections

    @staticmethod
    def moment_section(session: SessionSummary, language: Language) -> str:
        """The story moment: date, what happened before the scene and the day's weather."""
        if not session.date:
            return ""
        moment = prompt_text("moment.date", language, date=story_date_text(language, session.date))
        if session.time_note:
            moment += " " + prompt_text("moment.before_scene", language, note=session.time_note)
        if session.weather:
            moment += "\n" + prompt_text("moment.weather", language, weather=weather_text(language, session.weather))
        return moment

    def create(self, selection: SceneSelection, adapt_opening: Callable[[Session, str], str] | None = None) -> Session:
        campaign = self.campaign(selection.campaign)
        self.check_no_open_scene(campaign.id)
        self.copy_world_cards(campaign)
        session = self.prepare_scene(selection, campaign, adapt_opening)
        self.save(session)
        if campaign.player != session.player:
            campaign.player = session.player
            self.save_campaign(campaign)
        return session

    def check_no_open_scene(self, campaign_id: Slug, closing: Slug | None = None) -> None:
        """Refuse a new scene while the campaign has an open one, other than the one being closed."""
        for scene in self.summaries():
            if scene.campaign == campaign_id and not scene.closed and scene.id != closing:
                names = [self.npc_name(scene, character) for character in scene.characters]
                title = " · ".join([*names, self.scene_location_name(scene)])
                raise SceneStillOpen("error.scene.still_open", scene=title)

    def prepare_scene(
        self, selection: SceneSelection, campaign: Campaign, adapt_opening: Callable[[Session, str], str] | None = None,
    ) -> Session:
        """Prepare an opening at the supplied date before writing the scene or changing the campaign."""
        if selection.custom_location is not None:
            opening = selection.custom_location.introduction
        else:
            assert selection.location is not None
            opening = self.location_opening(campaign.world, selection.location)
            if opening is None:
                raise MissingFile("error.storage.missing_file", path=f"{selection.location}/{LOCATION_OPENING}")
        check_scene_size(len(selection.characters))
        for character in selection.characters:
            self.read_card(campaign.cards, "characters", character)
        player = selection.player or campaign.player
        self.read_card(campaign.cards, "players", player)
        if any(scene.campaign == campaign.id and scene.date == campaign.date for scene in self.summaries()):
            raise StoryDateTaken("error.scene.date_taken", date=partial(story_date_text, date=campaign.date))
        session = Session(
            **selection.model_dump(exclude={"player"}),
            world=campaign.world,
            player=player,
            date=campaign.date,
            started_on=campaign.date,
            weather=campaign.weather(campaign.date),
            id=uuid4().hex,
            updated_at=datetime.now(UTC),
            messages=[],
            player_start=0 if selection.player_present else None,
        )
        if adapt_opening is not None:
            opening = adapt_opening(session, opening)
        if opening:
            session.messages.append(Message(role="assistant", content=opening))
        if session.mode == "turns":
            session.start_turns()
        return session

    def summaries(self) -> list[SessionSummary]:
        sessions = []
        for path in self.worlds_dir.glob(f"*/{CAMPAIGNS}/*/{SCENES}/*.json"):
            try:
                sessions.append(self.read(path.stem))
            except (OSError, ProjectDataError) as error:
                logger.warning("Could not read session %s. %s", path.name, error)
        sessions.sort(key=lambda session: session.updated_at, reverse=True)
        return [
            SessionSummary.model_validate(session.model_dump(include=set(SessionSummary.model_fields)))
            for session in sessions
        ]

    def scene_path(self, session: SessionSummary) -> Path:
        return self.campaign_dir(session.world, session.campaign) / SCENES / f"{session.id}.json"

    def read(self, session_id: Slug) -> Session:
        paths = list(self.worlds_dir.glob(f"*/{CAMPAIGNS}/*/{SCENES}/{session_id}.json"))
        if len(paths) != 1:
            raise MissingFile("error.scene.not_found")
        path = paths[0]
        try:
            session = Session.model_validate_json(read_text(path))
        except ValidationError as error:
            raise ProjectDataError("error.scene.unreadable", file=path.name) from error
        if self.scene_path(session) != path:
            raise ProjectDataError("error.scene.inconsistent", file=path.name)
        if session.weather is None and session.date and session.started_on:
            session.weather = self.campaign(session.campaign).weather(session.date)
        return session

    def save(self, session: Session) -> None:
        write_atomically(self.root, self.scene_path(session), session.model_dump_json(indent=2).encode("utf-8") + b"\n")
