from typing import Annotated, Any, Literal, NamedTuple, Self

from pydantic import AwareDatetime, BaseModel, Field, PositiveInt, StringConstraints, model_validator

from app.core.story_time import MOMENTS, DailyWeather, Moment, Season, StoryDate, daily_weather
from app.i18n import AppError, translate


SLUG_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$"
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN)]
LOCATION_SEGMENT = r"\w(?:[\w '-]*[\w'-])?"
LOCATION_ID_PATTERN = rf"^{LOCATION_SEGMENT}(?:/{LOCATION_SEGMENT})*$"
LocationId = Annotated[str, StringConstraints(pattern=LOCATION_ID_PATTERN)]
MessageIndex = Annotated[int, Field(ge=0, strict=True)]
# How a scene is played: the narrator answers every turn, or the narrator and each NPC with a card take turns.
SceneMode = Literal["narrator", "turns"]
# How long the replies of the narrator and of the characters are.
Verbosity = Literal["brief", "balanced", "descriptive"]
# The seats of a round in a scene in turns, beside the NPCs' slugs, which cannot start with "@".
NARRATOR_SEAT = "@narrator"
PLAYER_SEAT = "@player"
# The NPCs who can take part in a scene, counting those who left: the world analysis reports on all of them.
MAX_SCENE_NPCS = 10


class LibraryEntry(BaseModel):
    id: Slug
    name: str


class LocationLabel(LibraryEntry):
    id: LocationId


class LocationEntry(LocationLabel):
    selectable: bool


class LocationFolder(LocationEntry):
    has_description: bool


class WorldEntry(LibraryEntry):
    locations: list[LocationEntry]
    characters: list[LibraryEntry]
    players: list[LibraryEntry]


CampaignName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
# The plot or direction the player wants for the campaign, which the narrator always receives.
CampaignDirection = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class CampaignRequest(BaseModel):
    name: CampaignName
    world: Slug
    player: Slug
    start_season: Season = "primavera"
    direction: CampaignDirection = ""


class CampaignChange(BaseModel):
    """What the player can change of a campaign after creating it."""

    name: CampaignName
    direction: CampaignDirection


CardText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


class TimeAdvance(BaseModel):
    """How much story time passes when a scene ends."""

    # "nessuno" keeps the date, so several scenes in a row can share the same moment.
    kind: Literal["nessuno", "stesso_giorno", "giorni"]
    days: PositiveInt = 1
    moment: Moment = "mattina"

    def apply(self, date: StoryDate) -> StoryDate:
        if self.kind == "nessuno":
            return date
        if self.kind == "giorni":
            return date.advance(self.days, self.moment)
        if MOMENTS.index(self.moment) <= MOMENTS.index(date.moment):
            raise AppError(
                "error.time.same_day_moment", status_code=422,
                moment=lambda language: translate(language, f"moment.{date.moment}"),
            )
        return date.advance(0, self.moment)


TimeNote = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1200)]


class TimeSkip(TimeAdvance):
    """Story time passing, with what happened meanwhile."""

    note: TimeNote = ""


class CardSource(NamedTuple):
    """Where the cards of NPCs and player characters are read: a world, or a campaign's own copies."""

    world: str
    campaign: str | None = None


class CampaignOrigin(BaseModel):
    """The campaign and the checkpoint a loaded campaign continues from."""

    campaign: Slug
    checkpoint: Slug
    # The checkpoint name when it was loaded: the checkpoint may be renamed or deleted later.
    name: str


class Campaign(CampaignRequest):
    id: Slug
    created_at: AwareDatetime
    date: StoryDate = Field(default_factory=StoryDate)
    # Keep the original seed when a checkpoint is loaded into a new campaign.
    weather_seed: Slug | None = None
    # Whether the model proposes what the NPCs do off screen when story time passes.
    offscreen: bool = True
    origin: CampaignOrigin | None = None

    def weather(self, date: StoryDate) -> DailyWeather:
        return daily_weather(self.weather_seed or self.id, date)

    @property
    def cards(self) -> CardSource:
        return CardSource(self.world, self.id)


class CustomLocation(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\r\n]+$")]
    introduction: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class SceneSelection(BaseModel):
    campaign: Slug
    location: LocationId | None = None
    custom_location: CustomLocation | None = None
    character: Slug | None = None
    characters: list[Slug] = Field(default_factory=list)
    # The player character of the scene; without one, the last one used in the campaign.
    player: Slug | None = None
    # What happened in the story time before this scene, written by the player when the previous one ended.
    time_note: TimeNote = ""
    mode: SceneMode = "narrator"
    # In a scene in turns the player character may be absent at the opening and enter later; never saved with the scene.
    player_present: Annotated[bool, Field(exclude=True)] = True

    @model_validator(mode="after")
    def validate_location(self) -> Self:
        if (self.location is None) == (self.custom_location is None):
            raise ValueError("Indica un luogo del mondo oppure una scena temporanea.")
        if not self.player_present and self.mode != "turns":
            raise ValueError("Solo in una scena a turni il personaggio del giocatore può essere fuori scena.")
        return self

    @model_validator(mode="after")
    def normalize_cast(self) -> Self:
        if "characters" not in self.model_fields_set and self.character is not None:
            self.characters = [self.character]
        if len(set(self.characters)) != len(self.characters):
            raise ValueError("Lo stesso PNG compare più volte nella scena.")
        first = self.characters[0] if self.characters else None
        if self.character is not None and self.character != first:
            raise ValueError("Il PNG della scena deve corrispondere al primo nell'elenco.")
        self.character = first
        return self


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    # On a hidden user request to the narrator: a passed turn or a character entrance.
    opening_pass: bool = False
    # On a story turn or hidden request that asks the narrator to bring NPCs in together in their reply.
    character_intros: list[Slug] = Field(default_factory=list)
    # On a hidden user request that asks the narrator to have specific NPCs leave the scene.
    character_outros: list[Slug] = Field(default_factory=list)
    # The player's out-of-game direction for a passed turn.
    direction: str | None = None
    # On both messages of an out-of-game exchange between the player and the narrator.
    out_of_game: bool = False
    # The versions of the last narrator reply, while the player can still choose among them.
    variants: list[str] = Field(default_factory=list)
    # The player's direction for each version, aligned with variants; empty for a version without one.
    variant_directions: list[str] = Field(default_factory=list)
    # Set on the transcript marker when time passes inside an open scene.
    story_date: StoryDate | None = None
    # In a scene in turns: the NPC who played a turn, on its reply; without it the role tells the author.
    author: Slug | None = None
    # On an NPC turn in which the NPC had nothing to add.
    passed: bool = False
    # Whether each version of an NPC turn is a pass, aligned with variants.
    variant_passes: list[bool] = Field(default_factory=list)
    # On the hidden request that opens a turn of the narrator or of an NPC in a scene in turns.
    turn_request: bool = False

    @model_validator(mode="before")
    @classmethod
    def read_single_intro(cls, data: Any) -> Any:
        if isinstance(data, dict) and "character_intro" in data:
            data = dict(data)
            intro = data.pop("character_intro")
            if intro is not None:
                data.setdefault("character_intros", [intro])
        return data

    def drop_variants(self) -> None:
        self.variants = []
        self.variant_directions = []
        self.variant_passes = []

    @property
    def in_story(self) -> bool:
        """Whether the message belongs to the story told: analyses and summaries read only these."""
        return not (self.opening_pass or self.out_of_game or self.passed)

    @property
    def narrated(self) -> bool:
        """Whether the message is narration, or an NPC turn, that memories and world updates can quote."""
        return self.role == "assistant" and not (self.out_of_game or self.passed)


class SessionSummary(SceneSelection):
    id: Slug
    world: Slug
    player: Slug
    updated_at: AwareDatetime
    date: StoryDate | None = None
    closed: bool = False
    # The first transcript message where each NPC is present, indexed from zero.
    character_starts: dict[Slug, MessageIndex] = Field(default_factory=dict)
    # The first transcript message where an NPC who left the scene is absent.
    character_exits: dict[Slug, MessageIndex] = Field(default_factory=dict)
    # The first transcript message where the player character is present, None until they enter a scene in turns.
    player_start: MessageIndex | None = 0

    @model_validator(mode="after")
    def normalize_character_starts(self) -> Self:
        if "character_starts" not in self.model_fields_set:
            self.character_starts = dict.fromkeys(self.characters, 0)
        if self.character_starts.keys() != set(self.characters):
            raise ValueError("Ogni PNG della scena deve avere un punto da cui è presente.")
        starts = self.character_starts
        if any(end <= starts.get(character, end) for character, end in self.character_exits.items()):
            raise ValueError("Un PNG può uscire di scena solo dopo esservi entrato.")
        if not self.character_exits.keys() <= set(self.characters):
            raise ValueError("Può uscire di scena solo un PNG della scena.")
        return self

    @property
    def cards(self) -> CardSource:
        return CardSource(self.world, self.campaign)

    def present_characters(self) -> list[Slug]:
        return [character for character in self.characters if character not in self.character_exits]

    @property
    def player_in_scene(self) -> bool:
        return self.player_start is not None


class SceneCompaction(BaseModel):
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    compacted_messages: PositiveInt


class PromptCalibration(BaseModel):
    provider: str
    base_url: str
    model: str
    factor: Annotated[float, Field(ge=1, allow_inf_nan=False)]


def check_scene_size(npcs: int) -> None:
    """Refuse more NPCs than can take part in a scene."""
    if npcs > MAX_SCENE_NPCS:
        raise AppError("error.scene.too_many_npcs", status_code=409, limit=MAX_SCENE_NPCS)


def scene_character(session: SessionSummary, character: Slug | None, *, required: bool = False) -> Slug | None:
    if character is not None and character not in session.characters:
        raise AppError("error.scene.character_not_present", status_code=404)
    selected = character or session.character
    if required and selected is None:
        raise AppError("error.scene.no_character", status_code=422)
    return selected


class Session(SessionSummary):
    messages: list[Message]
    started_on: StoryDate | None = None
    weather: DailyWeather | None = None
    compaction: SceneCompaction | None = None
    prompt_calibration: PromptCalibration | None = None
    # In a scene in turns, the order of a round, which lasts across rounds, and the position of whoever plays now.
    turn_order: list[str] | None = None
    turn_index: Annotated[int, Field(ge=0)] = 0

    @model_validator(mode="before")
    @classmethod
    def read_turn_queue(cls, data: Any) -> Any:
        """Read the rest of a round saved by the first scenes in turns as an order that starts from it."""
        if isinstance(data, dict) and "turn_queue" in data:
            data = dict(data)
            queue = data.pop("turn_queue")
            if queue is not None and "turn_order" not in data:
                exits = data.get("character_exits") or {}
                cast = [character for character in data.get("characters", []) if character not in exits]
                full_round = [NARRATOR_SEAT, *cast, PLAYER_SEAT]
                data["turn_order"] = [*queue, *(seat for seat in full_round if seat not in queue)]
        return data

    def add_character(self, character: Slug, start: MessageIndex, *, after_current: bool = False) -> None:
        """Bring an NPC into the scene, or back into it after an exit.

        In a scene in turns the NPC takes the place of whoever plays now and plays next, or, after_current, the place
        right after them, when the entrance comes with the current turn.
        """
        if character not in self.characters:
            self.characters.append(character)
        self.character_exits.pop(character, None)
        self.character_starts[character] = start
        self.character = self.characters[0]
        if self.turn_order is not None and character not in self.turn_order:
            self.turn_order.insert(self.turn_index + 1 if after_current else self.turn_index, character)

    def remove_character(self, character: Slug, end: MessageIndex) -> None:
        """Record that an NPC left the scene before the message at end; the turn of whoever plays now stays theirs."""
        self.character_exits[character] = end
        self.leave_turns(character)

    def cancel_exit(self, character: Slug) -> None:
        """Take back an NPC's exit, as if they had never left; the turn of whoever plays now stays theirs."""
        del self.character_exits[character]
        if self.turn_order is not None:
            self.turn_order.insert(self.turn_index, character)
            self.turn_index += 1

    def drop_character(self, character: Slug) -> None:
        """Take back the entrance of an NPC who had never been in the scene, as if they had never come."""
        self.characters.remove(character)
        self.character_starts.pop(character)
        self.character_exits.pop(character, None)
        self.character = self.characters[0] if self.characters else None
        self.leave_turns(character)

    def leave_turns(self, character: Slug) -> None:
        if self.turn_order is not None and character in self.turn_order:
            position = self.turn_order.index(character)
            self.turn_order.remove(character)
            if position < self.turn_index:
                self.turn_index -= 1
            self.turn_index %= len(self.turn_order)

    def start_turns(self) -> None:
        """The first order: the narrator, the NPCs present in the order they entered the scene, then the player.

        The opening is the narrator's first turn, so the next one plays, again the narrator when nobody else is there.
        """
        present = sorted(self.present_characters(), key=lambda character: self.character_starts[character])
        self.turn_order = [NARRATOR_SEAT, *present, *([PLAYER_SEAT] if self.player_in_scene else [])]
        self.turn_index = 1 % len(self.turn_order)

    def current_seat(self) -> str | None:
        """Who plays now in a scene in turns, or None in a Narrator scene."""
        return None if self.turn_order is None else self.turn_order[self.turn_index]

    def next_turn(self, after: str | None = None) -> None:
        """Pass to the seat after whoever plays now, or after the given seat, starting a new round after the last."""
        if self.turn_order is not None:
            position = self.turn_index if after is None else self.turn_order.index(after)
            self.turn_index = (position + 1) % len(self.turn_order)

    def take_turn(self) -> None:
        """Put the player at the current position for good: whoever plays now and those after them move down by one.

        A player character not yet in the scene gets a seat here, and enters with their first message.
        """
        current = self.current_seat()
        if current not in (None, PLAYER_SEAT):
            if PLAYER_SEAT in self.turn_order:
                self.turn_order.remove(PLAYER_SEAT)
            self.turn_index = self.turn_order.index(current)
            self.turn_order.insert(self.turn_index, PLAYER_SEAT)

    def call_narrator(self) -> None:
        """Give the turn to the narrator now; the round goes on from its place."""
        if self.turn_order is not None:
            self.turn_index = self.turn_order.index(NARRATOR_SEAT)

    def date_at(self, message_number: int) -> StoryDate | None:
        for message in reversed(self.messages[:message_number]):
            if message.story_date is not None:
                return message.story_date
        return self.started_on or self.date

    @model_validator(mode="after")
    def check_character_presence(self) -> Self:
        for start in self.character_starts.values():
            if start >= max(1, len(self.messages)) or (self.messages and self.messages[start].opening_pass):
                raise ValueError("Il punto di presenza del PNG deve indicare un messaggio della scena.")
        if any(end > len(self.messages) for end in self.character_exits.values()):
            raise ValueError("L'uscita del PNG deve indicare un messaggio della scena.")
        if self.player_start is None and self.mode != "turns":
            raise ValueError("Solo in una scena a turni il personaggio del giocatore può essere fuori scena.")
        start = self.player_start
        if start and (start >= len(self.messages) or self.messages[start].role != "user"):
            raise ValueError("Il personaggio del giocatore entra in scena con un suo messaggio.")
        for index, message in enumerate(self.messages):
            if not message.character_intros:
                continue
            if (
                message.role != "user" or message.out_of_game
                or any(self.character_starts.get(character, -1) < index + 1 for character in message.character_intros)
                or index + 1 >= len(self.messages) or not self.messages[index + 1].narrated
            ):
                raise ValueError("L'ingresso del PNG deve coincidere con la risposta del narratore.")
        for index, message in enumerate(self.messages):
            if message.character_outros and (
                message.role != "user" or not message.opening_pass
                or index + 1 >= len(self.messages) or self.messages[index + 1].role != "assistant"
            ):
                raise ValueError("L'uscita narrata del PNG deve coincidere con la risposta del narratore.")
        return self

    @model_validator(mode="after")
    def wrap_turn_index(self) -> Self:
        # Scenes opened with the narrator alone were saved with an index past the end of the order.
        if self.turn_order:
            self.turn_index %= len(self.turn_order)
        return self

    @model_validator(mode="after")
    def check_compaction_boundary(self):
        if self.compaction is not None:
            cut = self.compaction.compacted_messages
            if (
                cut > len(self.messages)
                or self.messages[cut - 1].role != "assistant"
                or (cut < len(self.messages) and self.messages[cut].role != "user")
            ):
                raise ValueError("La compattazione deve terminare al confine tra due turni.")
        return self


class CharacterNotes(BaseModel):
    sheet: str
    memories: str | None


class ProjectDataError(AppError):
    status_code = 500


class MissingFile(AppError, FileNotFoundError):
    status_code = 404


class SceneClosed(AppError):
    status_code = 409


class SceneStillOpen(AppError):
    status_code = 409
