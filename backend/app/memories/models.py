import json
import re
from hashlib import sha256
from typing import Annotated, Any, Literal, Self
from unicodedata import normalize

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    StringConstraints,
    model_validator,
)

from app.core.models import Slug
from app.core.story_time import StoryDate
from app.llm.repetitions import Repetition
from app.scenes.transcript import STORED_QUOTE_LENGTH
from app.training.collection import DismissReason


# The longest short line of a memory.
GIST_LENGTH = 120
# The memories kept from a first-person recall of a whole presence of the NPC; the model is not told, since a cap in the
# prompt or the schema reads as a target.
RECALL_MAX = 6
MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=500)]
MemorySource = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]
Intensity = Literal["light", "strong", "indelible"]
INTENSITIES: tuple[Intensity, ...] = ("light", "strong", "indelible")
# The voice of a memory or profile section. New ones are in the first person; the third person is that of archives
# written before it, until they are converted.
MemoryVoice = Literal["third", "first"]


class MemoryEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_number: Annotated[int, Field(strict=True, gt=0)]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=STORED_QUOTE_LENGTH)]


class MemoryProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The quote comes first: structured output follows this order, so the memory is written from the quote.
    evidence: Annotated[list[MemoryEvidence], Field(min_length=1, max_length=3)]
    text: MemoryText
    source: MemorySource
    intensity: Intensity


class RecalledMemory(BaseModel):
    """A memory the NPC recalls in the first person, anchored to the message where its main fact happens."""

    model_config = ConfigDict(extra="forbid")

    # Structured output follows this order: the weight is decided first and sets how long the memory is.
    intensity: Intensity
    message: Annotated[int, Field(strict=True, gt=0)]
    memory: MemoryText
    # The short line that stays when the detail fades; cut to GIST_LENGTH by the app.
    gist: Annotated[str, StringConstraints(strip_whitespace=True)] = ""


class Recollection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memories: list[RecalledMemory]

    @model_validator(mode="after")
    def keep_the_strongest(self) -> Self:
        if len(self.memories) > RECALL_MAX:
            strongest = sorted(self.memories, key=lambda memory: INTENSITIES.index(memory.intensity), reverse=True)
            kept = {id(memory) for memory in strongest[:RECALL_MAX]}
            self.memories = [memory for memory in self.memories if id(memory) in kept]
        return self


class MemoryContent(BaseModel):
    text: MemoryText
    source: MemorySource
    intensity: Intensity | None = None


class MemoryEdit(MemoryContent):
    only_pending: bool = False
    expected: MemoryContent | None = None


class MemoryRepetition(Repetition):
    outcome: Literal["duplicate", "integration"]
    # The single memory that joins the two, for an integration.
    text: MemoryText | None = None
    source: MemorySource | None = None


class MemoryUnification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repetitions: Annotated[list[MemoryRepetition], Field(max_length=10)]


EntryStatus = Literal["pending", "approved", "dismissed", "archived"]


class MemoryEntry(MemoryProposal):
    id: Slug
    # Off-screen and merged memories have no transcript evidence of their own.
    evidence: Annotated[list[MemoryEvidence], Field(max_length=3)]
    # None for a memory written by hand with no scene.
    session: Slug | None
    message_numbers: list[int]
    origin: Literal["scene", "offscreen", "merge", "manual"] = "scene"
    # Memories from before intensities, and off-screen actions, never fade.
    intensity: Intensity = "indelible"
    # The ordinal day is kept for older archives and clients.
    day: PositiveInt | None = None
    story_date: StoryDate | None = None
    status: EntryStatus = "pending"
    pinned: bool = False
    # The memories a merge replaces: approving it archives them, undoing it restores them.
    merged_from: list[Slug] = Field(default_factory=list)
    # The model's wording, kept when the player rewrites the memory.
    proposed_text: str | None = None
    edited_by_hand: bool = False
    # Why Reorganize memories archived the memory; cleared when it is restored.
    archive_reason: str | None = None
    # The key of the heuristic check the proposal failed, kept while collecting training data.
    flagged_by: str | None = None
    # A first-person memory is written by the NPC: «I» is the NPC.
    voice: MemoryVoice = "third"
    # The memory in one short line: what the prompts keep of it once its detail has faded or when it is not about
    # the scene. None for memories written before it, by hand or merged: their text stands for it.
    gist: str | None = None

    @property
    def line(self) -> str:
        return self.gist or self.text

    def matches_content(self, content: MemoryContent | Self) -> bool:
        return (self.text, self.source, self.intensity) == (content.text, content.source, content.intensity)


# The sections of a profile proposal: a relationship, kept in the archive, or a slow change of the campaign card,
# applied to the card when approved.
ProfileSection = Literal["relationship", "ambition", "fears", "appearance", "personality"]
CARD_SECTIONS: tuple[ProfileSection, ...] = ("ambition", "fears", "appearance", "personality")


class ProfileVersion(BaseModel):
    """One version of a profile section: what the NPC thinks of a person, or a proposed change of its card.

    Older archives also hold «who they are now» sections, with no person: the campaign card says it now.
    """

    id: Slug
    section: ProfileSection = "relationship"
    person: str | None = None
    text: str
    # The state of a relationship, such as «fidanzata»; without it the bond of an earlier version, else the card's.
    bond: str | None = None
    # The bond in force when the model proposed the version, to show the change in the review.
    bond_before: str | None = None
    proposed_text: str | None = None
    # A change of the card: the text in force when proposed, and the change its approval made, for Undo.
    text_before: str | None = None
    change: Slug | None = None
    memories: list[Slug] = Field(default_factory=list)
    origin: Literal["model", "manual"]
    status: Literal["pending", "approved", "dismissed"] = "pending"
    created_at: AwareDatetime
    # A first-person section is written by the NPC: «I» is the NPC.
    voice: MemoryVoice = "third"


class CardChange(BaseModel):
    """A change to the campaign's copy of a character's card, with the card as it was before, for Undo."""

    id: Slug
    created_at: AwareDatetime
    origin: Literal["model", "manual"]
    # The front matter keys the change wrote; the body, for a change of the card's text.
    fields: list[str] = Field(default_factory=list)
    session: Slug | None = None
    story_date: StoryDate | None = None
    # The memories the model read for the change.
    memories: list[Slug] = Field(default_factory=list)
    # What became of each goal or commitment the change removed, in the model's words.
    closed: list[str] = Field(default_factory=list)
    before: str


class ProfileRun(BaseModel):
    """The last profile update of a scene, so that proposing again first takes it back."""

    session: Slug | None
    # The memories it read for the first time.
    read: list[Slug] = Field(default_factory=list)
    change: Slug | None = None


class MemoryArchive(BaseModel):
    """What an NPC remembers in a campaign, with the last analyzed message of each scene.

    Profile versions keep their approval order: the last approved version of a section is in force.
    """

    analyzed: dict[Slug, NonNegativeInt] = Field(default_factory=dict)
    entries: list[MemoryEntry] = Field(default_factory=list)
    profile: list[ProfileVersion] = Field(default_factory=list)
    # The memories already sent to the model for a clearer wording, so the next request reaches older ones.
    rewrite_examined: list[Slug] = Field(default_factory=list)
    # The memories the profile update has read: only the others are new to it.
    profile_read: list[Slug] = Field(default_factory=list)
    # The approved memories the last reorganization saw: End scene reorganizes again only once enough others arrive.
    reorganize_seen: list[Slug] = Field(default_factory=list)
    profile_run: ProfileRun | None = None
    # The latest changes to the campaign's card, oldest first.
    card_history: list[CardChange] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def read_legacy_rewrites(cls, value: Any) -> Any:
        """Older archives kept a pending rewrite inside the memory: it becomes a merge of that memory alone."""
        if not isinstance(value, dict) or not isinstance(value.get("entries"), list):
            return value
        entries: list[Any] = []
        for raw in value["entries"]:
            rewrite = raw.get("rewrite") if isinstance(raw, dict) else None
            if isinstance(raw, dict):
                raw = {key: field for key, field in raw.items() if key != "rewrite"}
            entries.append(raw)
            if isinstance(rewrite, dict):
                entries.append(rewrite_entry(MemoryEntry.model_validate(raw), rewrite["text"], rewrite["source"]))
        return {**value, "entries": entries}

    @model_validator(mode="after")
    def apply_legacy_archivings(self) -> "MemoryArchive":
        """Older archives kept proposed archivings waiting for review: they apply at once."""
        for entry in self.entries:
            if entry.archive_reason and entry.status == "approved":
                entry.status = "archived"
        return self


class MemoryState(BaseModel):
    """The campaign memories as seen from one scene."""

    analyzed_messages: NonNegativeInt = 0
    entries: list[MemoryEntry] = Field(default_factory=list)
    profile: list[ProfileVersion] = Field(default_factory=list)
    # The approved memories that have left the narrator's context by the scene's date.
    faded: list[Slug] = Field(default_factory=list)


class MemoryAnalysisResult(MemoryState):
    rejected_proposals: NonNegativeInt = 0
    archived: NonNegativeInt = 0


class EntryReview(BaseModel):
    status: EntryStatus
    only_pending: bool = False
    reason: DismissReason | None = None
    expected: MemoryContent | None = None


class ManualMemory(BaseModel):
    """A memory the player adds by hand.

    It may name a scene of the campaign and, in it, a reply in which the character lives the fact, with a quote from
    it; the scene's panel always gives reply and quote, the Campaign window never a quote.
    """

    session: Slug | None = None
    message: NonNegativeInt | None = None
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=STORED_QUOTE_LENGTH)] | None = None
    text: MemoryText
    source: MemorySource
    intensity: Intensity


ProfileText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=1000)]
Bond = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]


class ManualProfile(BaseModel):
    """A relationship written by hand; how the character is now is written on the campaign's card."""

    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    bond: Bond = ""
    text: ProfileText


class PinRequest(BaseModel):
    pinned: bool


def rewrite_entry(memory: MemoryEntry, text: str, source: str) -> MemoryEntry:
    """A clearer wording of an approved memory, proposed as a merge of that memory alone, in the first person."""
    return memory.model_copy(update={
        "id": memory_id(f"{memory.id} {text} {source}"), "text": text, "source": source, "origin": "merge",
        "merged_from": [memory.id], "status": "pending", "pinned": False, "proposed_text": None,
        "archive_reason": None, "voice": "first",
    })


def profile_version_id(person: str | None, text: str, origin: str, bond: str | None = None) -> str:
    parts = [person, text, origin, *([bond] if bond else [])]
    return sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


def memory_id(text: str) -> str:
    """The same id for memories that differ only in case, spacing and punctuation."""
    key = " ".join(re.findall(r"\w+", normalize("NFKC", text).casefold()))
    return sha256(key.encode("utf-8")).hexdigest()
