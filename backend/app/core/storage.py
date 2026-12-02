import logging
import os
import re
from collections.abc import Collection
from contextlib import ExitStack
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable, Literal, TypeVar
from unicodedata import normalize
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from app.core.models import (
    LOCATION_ID_PATTERN,
    PLAYER_SEAT,
    SLUG_PATTERN,
    Campaign,
    CampaignRequest,
    CharacterNotes,
    LibraryEntry,
    LocationEntry,
    LocationFolder,
    LocationId,
    LocationLabel,
    LocationRequest,
    Message,
    MissingFile,
    ProjectDataError,
    SceneClosed,
    SceneSelection,
    Session,
    SessionSummary,
    Slug,
    StoryDateTaken,
    TimeAdvance,
    TimeSkip,
    WorldEntry,
)
from app.core.story_time import StoryDate
from app.i18n import DEFAULT_LANGUAGE, AppError, Language, story_date_text


FIRST_HEADING = re.compile(r"^#[ \t]+([^\n]+)\n?", re.MULTILINE)
MARKDOWN_LINK = re.compile(r"\[([^\]\n]+)\]\([^)\n]*\)")
HEADING_MARKS = re.compile(r"^#{1,6}(?=[ \t])", re.MULTILINE)
WORLD_CARD = "lore.md"
# The people of a world: the NPCs and the player characters, each with its folder and card.
CastKind = Literal["characters", "players"]
CAST = {
    "characters": ("personaggi", "character.md"),
    "players": ("giocatori", "player.md"),
}
PLAYER_REPUTATION = "reputation.md"
REPUTATION_RULE = (
    "È ciò che si sa del personaggio del giocatore e presso chi. Un PNG lo conosce se appartiene all'ambiente "
    "indicato, ovunque si svolga la scena; altrimenti al massimo ne ha sentito parlare vagamente."
)
LOCATION_CARD = "luogo.md"
LOCATION_OPENING = "opening.md"
# The folder of an NPC's, a player character's or a location's images: never the id of a location inside it.
GALLERY_FOLDER = "images"
CAMPAIGN_FILE = "campagna.json"
# The order chosen by the player for the entries of a folder, as a list of their ids.
ORDER_FILE = "ordine.json"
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


def write_atomically(
    project_root: Path, destination: Path, data: bytes, *, overwrite: bool = True,
) -> os.stat_result | None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_dir = project_root / ".local" / "writes"
    temporary_dir.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=temporary_dir, delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            temporary.replace(destination)
        else:
            published = temporary.stat()
            destination.hardlink_to(temporary)
            return published
    finally:
        temporary.unlink(missing_ok=True)


def remove_published_file(path: Path, published: os.stat_result | None) -> None:
    """Roll back only a file that still matches this request's write."""
    if published is None:
        return
    try:
        current = path.lstat()
        if os.path.samestat(current, published) and (current.st_mtime_ns, current.st_size) == (
            published.st_mtime_ns, published.st_size,
        ):
            path.unlink()
    except FileNotFoundError:
        pass
    except OSError as error:
        logger.warning("Could not roll back creation of %s. %s", path, error)


class Project:
    """The game files: the configuration in config/ and the worlds, with everything played in them, in mondi/."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.config_dir = self.root / "config"
        self.settings_path = self.config_dir / "settings.json"
        self.worlds_dir = self.root / "mondi"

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
                characters=self.cast(world.id, "characters"),
                players=self.cast(world.id, "players"),
            )
            for world in self.entries(self.worlds_dir, WORLD_CARD)
        ]

    def display_name(self, path: Path) -> str:
        heading = FIRST_HEADING.search(read_text(path))
        return heading[1].strip() if heading else path.parent.name

    def world_card(self, world: Slug) -> str:
        return read_text(self.worlds_dir / world / WORLD_CARD)

    def cast_dir(self, world: Slug, kind: CastKind) -> Path:
        return self.worlds_dir / world / CAST[kind][0]

    def card_path(self, world: Slug, kind: CastKind, slug: Slug) -> Path:
        return self.cast_dir(world, kind) / slug / CAST[kind][1]

    def cast(self, world: Slug, kind: CastKind) -> list[LibraryEntry]:
        return self.entries(self.cast_dir(world, kind), CAST[kind][1])

    def card(self, world: Slug, kind: CastKind, slug: Slug) -> str:
        """The card text with each Markdown link reduced to its text: links connect the files, models need the names."""
        return MARKDOWN_LINK.sub(r"\1", read_text(self.card_path(world, kind, slug)))

    def player_reputation(self, world: Slug, player: Slug) -> str:
        """What is known about the player character and among whom, from the optional reputation.md."""
        path = self.card_path(world, "players", player).with_name(PLAYER_REPUTATION)
        return MARKDOWN_LINK.sub(r"\1", read_text(path)) if path.is_file() else ""

    def npc_name(self, session: SessionSummary, character: Slug | None = None) -> str:
        character = character or session.character
        if character is None:
            raise AppError("error.scene.no_character", status_code=404)
        return self.display_name(self.card_path(session.world, "characters", character))

    def player_name(self, session: SessionSummary) -> str:
        card = self.card_path(session.world, "players", session.player)
        return self.display_name(card) if card.is_file() else session.player

    def scene_authors(self, session: SessionSummary) -> dict[str, str] | None:
        """In a scene in turns, the name of each NPC of the scene and of the player character, by seat."""
        if session.mode != "turns":
            return None
        names = {character: self.npc_name(session, character) for character in session.characters}
        return {**names, PLAYER_SEAT: self.player_name(session)}

    def create_cast_card(self, world: Slug, kind: CastKind, markdown: str) -> LibraryEntry:
        self.world_card(world)
        return self.create_card(self.cast_dir(world, kind), CAST[kind][1], markdown)

    def location_dir(self, world: Slug) -> Path:
        return self.worlds_dir / world / "luoghi"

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
            card = self._location_file(world, location, LOCATION_CARD)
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
            for filename in (LOCATION_CARD, LOCATION_OPENING)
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
        files = (self._location_file(world, location, filename) for filename in (LOCATION_CARD, LOCATION_OPENING))
        path = next((path for path in files if path is not None), None)
        return path.parent if path is not None else None

    @staticmethod
    def _location_folder_name(location: LocationId) -> str:
        folder = Path(location).name
        name = re.sub(r"[-_]+", " ", folder).strip() or folder
        return name[:1].upper() + name[1:]

    def location_entry(self, world: Slug, location: LocationId) -> LocationEntry:
        card = self._location_file(world, location, LOCATION_CARD)
        selectable = self._location_file(world, location, LOCATION_OPENING) is not None
        if card is None and not selectable:
            raise MissingFile("error.storage.missing_file", path=f"{location}/{LOCATION_CARD}")
        name = self.display_name(card) if card is not None else self._location_folder_name(location)
        return LocationEntry(id=location, name=name, selectable=selectable)

    def location_card(self, world: Slug, location: LocationId) -> str:
        path = self._location_file(world, location, LOCATION_CARD)
        return read_text(path) if path is not None else ""

    def location_name(self, world: Slug, location: LocationId) -> str:
        path = self._location_file(world, location, LOCATION_CARD)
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

    def location_context(self, world: Slug, location: LocationId) -> str:
        """The card under the scene heading, with its placement and the cards of the locations containing it."""
        card = demote_headings(self.location_card(world, location) or f"# {self._location_folder_name(location)}", 1)
        names = self.location_names(world, location)
        if len(names) == 1:
            return card
        sections = [f"Collocazione, dal più interno al più esterno: {' › '.join(names)}.", card]
        parent_cards = [
            demote_headings(description, 2) for ancestor in self.location_ancestors(world, location)
            if (description := self.location_card(world, ancestor.id))
        ]
        if parent_cards:
            sections += ["## Luoghi che contengono quello della scena", *parent_cards]
        return "\n\n".join(sections)

    def create_card(self, directory: Path, card: str, markdown: str, extra: dict[str, str] | None = None) -> LibraryEntry:
        """Add a card in a new folder named after its first heading, with optional extra files."""
        heading = FIRST_HEADING.search(markdown)
        if not heading:
            raise ProjectDataError("error.card.missing_title")
        name = heading[1].strip()
        slug = slugify(name)
        if not slug:
            raise ProjectDataError("error.card.invalid_name")
        if slug == GALLERY_FOLDER and card == LOCATION_CARD:
            raise ProjectDataError("error.card.reserved_name", name=name)
        folder = directory / slug
        try:
            folder.mkdir(parents=True)
        except FileExistsError as error:
            raise AppError("error.card.exists", status_code=409, name=name) from error
        write_atomically(self.root, folder / card, f"{markdown}\n".encode("utf-8"))
        for filename, text in (extra or {}).items():
            write_atomically(self.root, folder / filename, f"{text}\n".encode("utf-8") if text else b"")
        return LibraryEntry(id=slug, name=name)

    def create_location(self, world: Slug, request: LocationRequest) -> LocationEntry:
        """Create a new folder or add the missing files to an existing location folder."""
        self.world_card(world)
        directory = self.location_dir(world)
        if directory.resolve() != directory:
            raise MissingFile("error.storage.missing_file", path="luoghi/")
        parent = request.parent
        if parent is not None:
            directory /= parent
            # The chooser uses the real folder paths, without following directory links.
            if (
                not is_location_id(parent)
                or not directory.is_dir()
                or directory.resolve() != directory
            ):
                raise MissingFile("error.storage.missing_file", path=f"luoghi/{parent}/")
        playable = request.playable if request.playable is not None else bool(request.opening)
        if not request.create_new:
            assert parent is not None
            return self._add_location_files(world, parent, directory, request, playable)
        entry = self.create_card(
            directory, LOCATION_CARD, request.markdown, {LOCATION_OPENING: request.opening} if playable else None,
        )
        location = f"{parent}/{entry.id}" if parent is not None else entry.id
        return LocationEntry(id=location, name=entry.name, selectable=playable)

    def _add_location_files(
        self, world: Slug, location: LocationId, directory: Path, request: LocationRequest, playable: bool,
    ) -> LocationEntry:
        files: dict[str, str] = {}
        if request.markdown:
            files[LOCATION_CARD] = request.markdown
        if playable and (request.opening or self._location_file(world, location, LOCATION_OPENING) is None):
            files[LOCATION_OPENING] = request.opening
        for filename in files:
            if os.path.lexists(directory / filename):
                raise AppError("error.card.exists", status_code=409, name=filename)
        with ExitStack() as rollback:
            for filename, text in files.items():
                path = directory / filename
                data = f"{text}\n".encode("utf-8") if text else b""
                try:
                    published = write_atomically(self.root, path, data, overwrite=False)
                except FileExistsError as error:
                    raise AppError("error.card.exists", status_code=409, name=filename) from error
                rollback.callback(remove_published_file, path, published)
            entry = self.location_entry(world, location)
            rollback.pop_all()
            return entry

    def campaigns(self) -> list[Campaign]:
        campaigns = []
        for path in self.worlds_dir.glob(f"*/campagne/*/{CAMPAIGN_FILE}"):
            try:
                campaigns.append(self.campaign(path.parent.name))
            except (OSError, ProjectDataError) as error:
                logger.warning("Could not read campaign %s. %s", path.parent.name, error)
        return sorted(campaigns, key=lambda campaign: campaign.created_at)

    def campaign(self, campaign_id: Slug) -> Campaign:
        paths = list(self.worlds_dir.glob(f"*/campagne/{campaign_id}/{CAMPAIGN_FILE}"))
        if len(paths) != 1:
            raise MissingFile("error.campaign.not_found")
        try:
            campaign = Campaign.model_validate_json(read_text(paths[0]))
        except ValidationError as error:
            raise ProjectDataError("error.campaign.unreadable", campaign=campaign_id) from error
        if campaign.id != campaign_id or campaign.world != paths[0].parents[2].name:
            raise ProjectDataError("error.campaign.inconsistent", campaign=campaign_id)
        return campaign

    def create_campaign(self, request: CampaignRequest) -> Campaign:
        self.world_card(request.world)
        self.card(request.world, "players", request.player)
        campaign_id = uuid4().hex
        campaign = Campaign(
            **request.model_dump(), id=campaign_id, created_at=datetime.now(UTC),
            date=StoryDate(season=request.start_season), weather_seed=campaign_id,
        )
        self.save_campaign(campaign)
        return campaign

    def campaign_dir(self, world: Slug, campaign: Slug) -> Path:
        return self.worlds_dir / world / "campagne" / campaign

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

    def pass_time(self, session_id: Slug, skip: TimeSkip) -> tuple[Session, Campaign]:
        """Move the campaign date forward in the middle of a scene and mark the jump in the transcript."""
        session = self.read(session_id)
        if session.closed:
            raise SceneClosed("error.scene.closed")
        if session.messages and session.messages[-1].role != "assistant":
            raise AppError("error.scene.awaiting_reply", status_code=422)
        campaign = self.campaign(session.campaign)
        campaign.date = skip.apply(campaign.date)
        session.started_on = session.started_on or session.date
        session.date = campaign.date
        session.weather = campaign.weather(session.date)
        marker = f"*— {campaign.date.label()} —*"
        session.messages.append(Message(
            role="assistant", content=f"{marker}\n\n*{skip.note}*" if skip.note else marker, story_date=campaign.date,
        ))
        session.updated_at = datetime.now(UTC)
        self.save(session)
        self.save_campaign(campaign)
        return session, campaign

    def npc_campaign_dir(self, session: SessionSummary, character: Slug | None = None) -> Path:
        """Folder with what the NPC knows in the session's campaign."""
        character = character or session.character
        if character is None:
            raise AppError("error.scene.no_character", status_code=404)
        return self.campaign_dir(session.world, session.campaign) / CAST["characters"][0] / character

    def character_notes(self, session: Session, character: Slug | None = None) -> CharacterNotes:
        folder = self.npc_campaign_dir(session, character)
        sheet = self.card(session.world, "characters", folder.name)
        try:
            notes = read_text(folder / "appunti.md") or None
        except FileNotFoundError:
            notes = None
        return CharacterNotes(sheet=FIRST_HEADING.sub("", sheet, count=1).strip(), memories=notes)

    def prompt_rules(
        self,
        name: Literal[
            "roleplay", "character_turn", "memory", "memory_style", "memory_first_person", "memory_style_first_person",
        ],
        language: Language,
    ) -> str:
        return read_text(self.config_dir / "prompts" / language / f"{name}.md")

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
        self, session: Session, language: Language = DEFAULT_LANGUAGE, *, entering: Collection[Slug] = (),
        leaving: Collection[Slug] = (),
    ) -> str:
        sections = [self.prompt_rules("roleplay", language), *self.setting_sections(session)]
        present = [
            character for character in session.characters
            if character not in session.character_exits or character in leaving
        ]
        heading = "PNG principale" if len(present) == 1 else "PNG della scena"
        presence = []
        for character in session.characters:
            sheet = self.card(session.world, "characters", character)
            name = FIRST_HEADING.search(sheet)
            name = name[1].strip() if name else character
            if character not in present:
                exit_at = session.character_exits[character]
                excerpt = " ".join(session.messages[exit_at - 1].content.split())[:240]
                presence.append(
                    f"- {name}: ha lasciato la scena al messaggio {exit_at}, «{excerpt}». "
                    "Da allora non prende parte alla scena: non parla, non agisce, nessuno gli si rivolge come se "
                    "potesse rispondere e non sa cosa succede."
                )
                continue
            sections.append(f"# {heading}\n{sheet}")
            if character in leaving:
                presence.append(f"- {name}: è in scena e deve lasciarla nella prossima risposta.")
                continue
            start = session.character_starts[character]
            if start == 0:
                presence.append(f"- {name}: è presente dall'inizio della scena.")
            elif start < len(session.messages):
                excerpt = " ".join(session.messages[start].content.split())[:240]
                presence.append(f"- {name}: è presente dal messaggio {start + 1}, «{excerpt}». Era assente prima.")
            elif character in entering:
                presence.append(f"- {name}: finora assente, deve entrare in scena nella prossima risposta.")
            elif start == len(session.messages):
                presence.append(f"- {name}: è presente dal messaggio del giocatore a cui rispondi e lo ha sentito.")
            else:
                presence.append(
                    f"- {name}: è presente dalla risposta che stai per scrivere e non ha sentito il messaggio "
                    "del giocatore a cui rispondi."
                )
        if presence:
            sections.append("\n".join([
                "# Presenza e conoscenze dei PNG",
                "Rispetta i punti di presenza anche quando ricostruisci gli eventi da un riepilogo. "
                "Un PNG può conoscere fatti precedenti al suo arrivo se li conosceva già o ne è venuto a sapere in gioco. "
                "Usa la scheda, i ricordi e il punto di vista di ciascun PNG soltanto per quel personaggio.",
                *presence,
            ]))
        else:
            sections.append("# Presenza dei PNG\nNessun PNG assegnato. Interpreta il mondo e chi emerge dalla situazione.")
        sections.extend(self.player_sections(session))
        return "\n\n".join(sections)

    def setting_sections(self, session: Session) -> list[str]:
        """The world lore and the scene's location, as the prompts of a scene receive them."""
        world = self.world_card(session.world)
        if session.custom_location is not None:
            custom = session.custom_location
            location = f"## {custom.name}\n\n{custom.introduction}"
        else:
            assert session.location is not None
            location = self.location_context(session.world, session.location)
        return [f"# Lore del mondo\n{world}", f"# Luogo della scena\n{location}"]

    def player_sections(self, session: Session) -> list[str]:
        """The player character's observable details and reputation, then the story moment."""
        player = self.card(session.world, "players", session.player)
        # The first heading is library metadata, which may identify an otherwise unknown player.
        player = FIRST_HEADING.sub("", player, count=1).strip()
        sections = [f"# Personaggio del giocatore: dettagli osservabili\n{player}"]
        if reputation := self.player_reputation(session.world, session.player):
            sections.append(f"# Reputazione del personaggio del giocatore\n{REPUTATION_RULE}\n\n{reputation}")
        if session.date:
            moment = f"# Momento della storia\n{session.date.label()}."
            if session.time_note:
                moment += f" Prima di questa scena: {session.time_note}"
            if session.weather:
                moment += f"\nCondizioni del giorno: {session.weather.label()}."
            sections.append(moment)
        return sections

    def create(self, selection: SceneSelection, adapt_opening: Callable[[Session, str], str] | None = None) -> Session:
        campaign = self.campaign(selection.campaign)
        session = self.prepare_scene(selection, campaign, adapt_opening)
        self.save(session)
        if campaign.player != session.player:
            campaign.player = session.player
            self.save_campaign(campaign)
        return session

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
        for character in selection.characters:
            self.card(campaign.world, "characters", character)
        player = selection.player or campaign.player
        self.card(campaign.world, "players", player)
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
        for path in self.worlds_dir.glob("*/campagne/*/scene/*.json"):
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
        return self.campaign_dir(session.world, session.campaign) / "scene" / f"{session.id}.json"

    def read(self, session_id: Slug) -> Session:
        paths = list(self.worlds_dir.glob(f"*/campagne/*/scene/{session_id}.json"))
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
