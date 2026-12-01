from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, PositiveInt, StringConstraints, model_validator

from app.core.story_time import MOMENTS, DailyWeather, Moment, Season, StoryDate, daily_weather
from app.i18n import AppError, translate


SLUG_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$"
Slug = Annotated[str, StringConstraints(pattern=SLUG_PATTERN)]
LOCATION_SEGMENT = r"\w(?:[\w '-]*[\w'-])?"
LOCATION_ID_PATTERN = rf"^{LOCATION_SEGMENT}(?:/{LOCATION_SEGMENT})*$"
LocationId = Annotated[str, StringConstraints(pattern=LOCATION_ID_PATTERN)]
MessageIndex = Annotated[int, Field(ge=0, strict=True)]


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


class CampaignRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    world: Slug
    player: Slug
    start_season: Season = "primavera"


CardText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


class CardRequest(BaseModel):
    """A new card written from a template: its first heading is the name."""

    markdown: CardText


class LocationRequest(CardRequest):
    markdown: Annotated[str, StringConstraints(strip_whitespace=True, max_length=12000)] = ""
    opening: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] = ""
    parent: LocationId | None = None
    create_new: bool = True
    playable: bool | None = None

    @model_validator(mode="after")
    def check_destination(self) -> Self:
        if not self.create_new and self.parent is None:
            raise ValueError("Scegli una cartella esistente per il luogo.")
        return self


class TimeAdvance(BaseModel):
    """How much story time passes when a scene ends."""

    # Some time always passes: two scenes of a campaign never share a story date.
    kind: Literal["stesso_giorno", "giorni"]
    days: PositiveInt = 1
    moment: Moment = "mattina"

    def apply(self, date: StoryDate) -> StoryDate:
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
    """Story time passing in the middle of a scene, with what happened meanwhile."""

    note: TimeNote = ""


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

    @model_validator(mode="after")
    def validate_location(self) -> Self:
        if (self.location is None) == (self.custom_location is None):
            raise ValueError("Indica un luogo del mondo oppure una scena temporanea.")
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

    @property
    def in_story(self) -> bool:
        """Whether the message belongs to the story told: analyses and summaries read only these."""
        return not (self.opening_pass or self.out_of_game)

    @property
    def narrated(self) -> bool:
        """Whether the message is narration that memories and world updates can quote."""
        return self.role == "assistant" and not self.out_of_game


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

    def present_characters(self) -> list[Slug]:
        return [character for character in self.characters if character not in self.character_exits]


class SceneCompaction(BaseModel):
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    compacted_messages: PositiveInt


class PromptCalibration(BaseModel):
    provider: str
    base_url: str
    model: str
    factor: Annotated[float, Field(ge=1, allow_inf_nan=False)]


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

    def add_character(self, character: Slug, start: MessageIndex) -> None:
        """Bring an NPC into the scene, or back into it after an exit."""
        if character not in self.characters:
            self.characters.append(character)
        self.character_exits.pop(character, None)
        self.character_starts[character] = start
        self.character = self.characters[0]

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


class StoryDateTaken(AppError):
    status_code = 409


class SceneClosed(AppError):
    status_code = 409
