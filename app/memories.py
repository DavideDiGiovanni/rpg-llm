import json
import logging
import re
from difflib import SequenceMatcher
from functools import partial
from collections.abc import Collection, Iterator
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
from threading import RLock
from typing import Annotated, Any, Callable, Literal, Self
from unicodedata import normalize

from fastapi import APIRouter
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

from app.aliases import (
    PersonView,
    alias_pattern,
    campaign_people,
    name_key,
    plain,
    player_alias_keys,
    present_aliases,
    read_aliases,
)
from app.context import cut_points, estimate_tokens, generate_with_output_retry
from app.i18n import AppError, Language
from app.provider import (
    ChatMessage, ChatProvider, GameProfile, MemoryVoice, ProviderError, Settings, generate_structured_chat,
)
from app.storage import (
    Project, ProjectDataError, Session, SessionSummary, Slug, StoryDate, intro, without_title, write_atomically,
)
from app.tasks import CLAIMS
from app.training import DismissReason, append_jsonl, append_proposals, append_review, instructions_hash


# The stored quote is the transcript passage, which keeps the Markdown and quote marks the model drops.
STORED_QUOTE_LENGTH = 500
# Long quotes may differ from the transcript by a few copying slips, such as one changed word.
FUZZY_QUOTE_LENGTH = 40
FUZZY_QUOTE_SIMILARITY = 0.9
# Story days after which an unpinned memory of this intensity leaves the narrator's context.
FADE_DAYS = {"light": 30, "strong": 120}
# A memory that repeats this many consecutive words of the quoted message copies the narration.
COPIED_WORDS = 12
# The memories asked of each batch, one per episode; replies with a few more are still read.
MAX_PROPOSALS = 3
# The proposals accepted per batch while collecting training data; those after MAX_PROPOSALS are flagged.
COLLECTION_MAX_PROPOSALS = 5
# The memories a first-person recall may give for a whole presence of the NPC.
RECALL_MAX = 6


MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=500)]
MemorySource = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=300)]
Intensity = Literal["light", "strong", "indelible"]
INTENSITIES: tuple[Intensity, ...] = ("light", "strong", "indelible")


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


class MemoryAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposals: Annotated[list[MemoryProposal], Field(max_length=5)]


class RecalledMemory(BaseModel):
    """A memory the NPC recalls in the first person, anchored to the message where its main fact happens."""

    model_config = ConfigDict(extra="forbid")

    ricordo: MemoryText
    messaggio: Annotated[int, Field(strict=True, gt=0)]
    intensita: Intensity


class Recollection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ricordi: Annotated[list[RecalledMemory], Field(max_length=RECALL_MAX)]


class MemoryContent(BaseModel):
    text: MemoryText
    source: MemorySource
    intensity: Intensity | None = None


class MemoryEdit(MemoryContent):
    only_pending: bool = False
    expected: MemoryContent | None = None


class Repetition(BaseModel):
    """A new proposal that repeats an earlier item, by their numbers in the list sent to the model."""

    model_config = ConfigDict(extra="forbid")

    nuovo: Annotated[int, Field(strict=True, gt=0)]
    precedente: Annotated[int, Field(strict=True, gt=0)]


class MemoryRepetition(Repetition):
    esito: Literal["duplicato", "integrazione"]
    # The single memory that joins the two, for an integration.
    testo: MemoryText | None = None
    fonte: MemorySource | None = None


class MemoryUnification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ripetizioni: Annotated[list[MemoryRepetition], Field(max_length=10)]


EntryStatus = Literal["pending", "approved", "dismissed", "archived"]


class MemoryEntry(MemoryProposal):
    id: Slug
    # Off-screen and merged memories have no transcript evidence of their own.
    evidence: Annotated[list[MemoryEvidence], Field(max_length=3)]
    session: Slug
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

    def matches_content(self, content: MemoryContent | Self) -> bool:
        return (self.text, self.source, self.intensity) == (content.text, content.source, content.intensity)


class ProfileVersion(BaseModel):
    """One version of a profile section: who the NPC is now, or what they think of a person."""

    id: Slug
    person: str | None = None
    text: str
    proposed_text: str | None = None
    memories: list[Slug] = Field(default_factory=list)
    origin: Literal["model", "manual"]
    status: Literal["pending", "approved", "dismissed"] = "pending"
    created_at: AwareDatetime
    # A first-person section is written by the NPC: «I» is the NPC.
    voice: MemoryVoice = "third"


class MemoryArchive(BaseModel):
    """What an NPC remembers in a campaign, with the last analyzed message of each scene.

    Profile versions keep their approval order: the last approved version of a section is in force.
    """

    analyzed: dict[Slug, NonNegativeInt] = Field(default_factory=dict)
    entries: list[MemoryEntry] = Field(default_factory=list)
    profile: list[ProfileVersion] = Field(default_factory=list)
    # The memories already sent to the model for a clearer wording, so the next request reaches older ones.
    rewrite_examined: list[Slug] = Field(default_factory=list)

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


class MarkdownText(BaseModel):
    markdown: str


class MemoryReview(BaseModel):
    status: Literal["pending", "approved", "dismissed"]


class EntryReview(BaseModel):
    status: EntryStatus
    only_pending: bool = False
    reason: DismissReason | None = None
    expected: MemoryContent | None = None


class ManualMemory(BaseModel):
    """A memory the player adds by hand, with a quote from the narrator reply in which the NPC lives the fact."""

    message: NonNegativeInt
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=STORED_QUOTE_LENGTH)]
    text: MemoryText
    source: MemorySource
    intensity: Intensity


class PinRequest(BaseModel):
    pinned: bool


QUOTE_CORRECTION = "Copia un passaggio continuo e identico di un messaggio del narratore e usa il suo message_number."


class UnverifiedMemory(Exception):
    """A rejected proposal; its message goes to the memory log, and the correction to the model's second attempt.

    The check is a stable key that names the failed check in the logs and the training data.
    """

    def __init__(self, message: str, correction: str = QUOTE_CORRECTION, *, check: str) -> None:
        super().__init__(message)
        self.correction = correction
        self.check = check


class HeuristicMemory(UnverifiedMemory):
    """A proposal failing a check on its wording: discarded in play, flagged while collecting training data."""


class UnsupportedMemory(HeuristicMemory):
    pass


MemoryLog = Callable[[dict[str, Any]], None]
# Guards every read-modify-write of a memory archive, from memory analysis and profile updates alike.
ARCHIVE_LOCK = RLock()
GENERATED_NOTICE = "<!-- Generato dall'app dalle memorie approvate. Scrivi gli appunti in appunti.md. -->"

logger = logging.getLogger(__name__)
UNREADABLE_ANALYSIS = "error.memory_profile.unreadable"
QUOTE_MARKS = str.maketrans({"«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})
ROLE_LABELS = {"user": "giocatore", "assistant": "narratore"}
FIRSTHAND = {"it": "vissuto in prima persona", "en": "experienced firsthand"}
SECOND_PERSON = re.compile(r"(?<!\w)(?:tu|te|ti|tuo|tua|tuoi|tue|you|your|yours)(?!\w)", re.IGNORECASE)
NARRATOR_SOURCE = re.compile(r"narrat|ricord|memor", re.IGNORECASE)
MAX_BATCH_TOKENS = 4_000
RECENT_MEMORY_LIMIT = 8
MEMORY_CARRY_MESSAGES = 8
RELEVANCE_MESSAGES = 8
CORRECTION_RESERVE = 160
ANALYSIS_SCHEMA = MemoryAnalysis.model_json_schema()
RECALL_SCHEMA = Recollection.model_json_schema()
UNIFY_SCHEMA = MemoryUnification.model_json_schema()
UNIFY_LIMIT = 40
# Style shared by the tasks that edit memories.
UNIFY_INSTRUCTIONS = """Uniforma i ricordi del PNG indicato, così lo stesso fatto non compare due volte.
Ricevi i ricordi numerati in ordine: prima quelli già presenti, poi le nuove proposte, a partire dal
numero primo_nuovo. Le voci indicano la scena e i messaggi di origine, se disponibili. Per ogni nuova
proposta che racconta lo stesso episodio di un ricordo con un numero
più basso, indica in nuovo il suo numero e in precedente il numero del ricordo che ripete, con l'esito:
- duplicato, se la nuova proposta non aggiunge nulla al ricordo precedente;
- integrazione, se aggiunge dettagli importanti o racconta meglio il fatto principale: in testo scrivi
  un solo ricordo che conserva i fatti significativi e i nomi, senza aggiungere informazioni.
  In fonte unisci le fonti rilevanti.
Quando due voci riguardano lo stesso incontro, un saluto o un congedo ordinario appartiene a quel ricordo
e si può omettere. Esempio nella stessa scena: «Nora ha osservato Ada allontanarsi» e la nuova proposta
«Nora ha incontrato Ada nel bosco» si integrano in «Nora ha incontrato Ada nel bosco».
Un messaggio comune aiuta a riconoscere l'episodio; conserva fatti distinti anche se condividono una fonte.
Ogni ricordo compare al massimo in un'indicazione. Se nessuna nuova proposta ripete un
ricordo, restituisci {"ripetizioni":[]}.
Per un'integrazione, scrivi testo e fonte secondo queste regole di scrittura.
"""


def memory_style(project: Project, language: Language, voice: MemoryVoice = "third") -> str:
    """The writing rules of memories, shared by extraction, unification, rewrites and merges."""
    return project.prompt_rules("memory_style_first_person" if voice == "first" else "memory_style", language)


def memory_instructions(project: Project, language: Language, voice: MemoryVoice = "third") -> str:
    """The extraction prompt: the analysis rules followed by the writing rules."""
    rules = project.prompt_rules("memory_first_person" if voice == "first" else "memory", language)
    return f"{rules}\n\n{memory_style(project, language, voice)}"


def scene_character(session: SessionSummary, character: Slug | None, *, required: bool = False) -> Slug | None:
    if character is not None and character not in session.characters:
        raise AppError("error.scene.character_not_present", status_code=404)
    selected = character or session.character
    if required and selected is None:
        raise AppError("error.scene.no_character", status_code=422)
    return selected


def memory_dir(project: Project, session: SessionSummary, character: Slug | None = None) -> Path:
    path = project.npc_campaign_dir(session, character).resolve()
    if not path.is_relative_to(project.root):
        raise ProjectDataError("error.memories.outside_project")
    return path


def read_archive(project: Project, session: Session, character: Slug | None = None) -> MemoryArchive:
    path = memory_dir(project, session, character) / "memorie.json"
    try:
        archive = MemoryArchive.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return MemoryArchive()
    except (ValidationError, UnicodeError) as error:
        raise ProjectDataError("error.memories.unreadable_file", path=f"{path.parent.name}/{path.name}") from error
    if archive.analyzed.get(session.id, 0) > len(session.messages):
        raise ProjectDataError("error.memories.ahead_of_scene")
    return archive


def scene_view(archive: MemoryArchive, session: SessionSummary) -> MemoryState:
    return MemoryState(
        analyzed_messages=archive.analyzed.get(session.id, 0), entries=archive.entries, profile=archive.profile,
        faded=[entry.id for entry in archive.entries if entry.status == "approved" and faded(entry, session.date)],
    )


def faded(entry: MemoryEntry, today: StoryDate | None) -> bool:
    """Whether a memory has faded by the given story date: light and strong memories fade unless pinned."""
    days = FADE_DAYS.get(entry.intensity)
    if entry.pinned or days is None or today is None or entry.story_date is None:
        return False
    return today.ordinal - entry.story_date.ordinal > days


def joined_traits(entries: list[MemoryEntry]) -> dict[str, Any]:
    """The intensity and date of a memory joining others: the strongest intensity and the most recent date."""
    dates = [entry.story_date for entry in entries if entry.story_date is not None]
    return {
        "intensity": max((entry.intensity for entry in entries), key=INTENSITIES.index),
        "story_date": max(dates, key=lambda date: date.position) if dates else None,
    }


def read_memories(project: Project, session: Session, character: Slug | None = None) -> MemoryState:
    if character is None and session.character is None:
        return MemoryState()
    return scene_view(read_archive(project, session, character), session)


def save_archive(
    project: Project, session: SessionSummary, archive: MemoryArchive, character: Slug | None = None,
) -> None:
    """Save the archive and regenerate memorie.md from the approved entries."""
    folder = memory_dir(project, session, character)
    write_atomically(project.root, folder / "memorie.json", (archive.model_dump_json(indent=2) + "\n").encode("utf-8"))
    markdown = f"{GENERATED_NOTICE}\n\n{archive_markdown(project, session, archive, character)}\n"
    write_atomically(project.root, folder / "memorie.md", markdown.encode("utf-8"))


def archive_markdown(
    project: Project, session: SessionSummary, archive: MemoryArchive, character: Slug | None = None,
) -> str:
    """The text of memorie.md: the profile in force and every approved memory."""
    npc = project.npc_name(session, character)
    approved = [entry for entry in archive.entries if entry.status == "approved"]
    return memory_markdown(npc, current_profile(archive), approved)


def current_profile(archive: MemoryArchive) -> list[ProfileVersion]:
    """The version in force for each section: who the NPC is now first, then people by name."""
    current: dict[str | None, ProfileVersion] = {}
    for version in archive.profile:
        if version.status == "approved":
            current[version.person] = version
    return sorted(current.values(), key=lambda version: (version.person is not None, (version.person or "").casefold()))


def sentence(text: str) -> str:
    text = text.strip()
    return text if text[-1] in ".!?…»\"" else f"{text}."


def memory_markdown(npc: str, profile: list[ProfileVersion], entries: list[MemoryEntry]) -> str:
    lines = [
        f"# Memorie di {npc}",
        "",
        f"Ricordi e opinioni soggettivi di {npc} in questa campagna; gli altri personaggi conoscono soltanto "
        "ciò che hanno appreso. Quando il profilo contrasta con la scheda di base, vale il profilo.",
    ]
    if any(item.voice == "first" for item in [*profile, *entries]):
        lines += ["", f"Le parti in prima persona le ha scritte {npc}: «io» è {npc}."]
    now = [version for version in profile if version.person is None]
    if now:
        lines += ["", "## Chi è ora", "", now[0].text]
    people = [version for version in profile if version.person is not None]
    if people:
        lines += ["", "## Cosa pensa di…"]
        for version in people:
            lines += ["", f"### {version.person}", "", version.text]
    # One plain sentence per memory: sources stay in the archive and in the review panel.
    pinned = [sentence(entry.text) for entry in entries if entry.pinned]
    others = [sentence(entry.text) for entry in entries if not entry.pinned]
    if pinned:
        lines += ["", "## Ricordi importanti", "", *pinned]
    if others or not pinned:
        lines += ["", "## Ricordi", "", *(others or ["Nessun ricordo approvato."])]
    return "\n".join(lines)


def memory_log_path(project: Project) -> Path:
    return project.root / ".local" / "logs" / "memory-analysis.jsonl"


# The full request of a model call: kept in its record for the training data, left out of the memory log.
REQUEST_FIELDS = ("prompt", "schema")


def append_memory_log(project: Project, record: dict[str, Any]) -> None:
    append_jsonl(memory_log_path(project), {key: value for key, value in record.items() if key not in REQUEST_FIELDS})


def record_analysis(project: Project, record: dict[str, Any], *, collecting: bool) -> None:
    """Write a Memory profile call to the memory log and, while collecting training data, with its full request."""
    append_memory_log(project, record)
    if collecting and record.get("prompt"):
        append_proposals(project, {**record, "instructions_hash": instructions_hash(record["prompt"][0]["content"])})


def ask_structured[M: BaseModel](
    project: Project, provider_factory: Callable[[GameProfile], ChatProvider], profile: GameProfile,
    messages: list[ChatMessage], schema: dict,
    model: type[M], record: dict[str, Any], *, context_too_small: str = "error.memory_profile.context_too_small",
    truncated: str = "error.memory_profile.truncated", retry_truncated: bool = True, collecting: bool = False,
) -> tuple[M, dict[str, Any]]:
    """Ask the model for JSON matching the schema and read it as model.

    Return the reply and its log record, which the caller completes with the outcome of each proposal and writes
    with record_analysis. A failure is written before it is raised, to the training data too while collecting.
    """
    if estimate_tokens(messages) > profile.options.num_ctx - profile.options.num_predict:
        raise AppError(context_too_small, status_code=422)
    record = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"), "model": profile.model, **record,
        "prompt": messages, "schema": schema,
    }

    def failure(error: ProviderError) -> ProviderError:
        record_analysis(project, {**record, "error": str(error)}, collecting=collecting)
        return error

    try:
        result = (
            generate_with_output_retry(profile, provider_factory, messages, schema=schema) if retry_truncated
            else generate_structured_chat(provider_factory(profile), messages, schema)
        )
    except ProviderError as error:
        raise failure(error)
    record |= {"done_reason": result.done_reason, "response": result.content}
    if result.done_reason == "length":
        raise failure(ProviderError(truncated))
    try:
        return model.model_validate_json(result.content), record
    except ValidationError as error:
        raise failure(ProviderError(UNREADABLE_ANALYSIS)) from error


def scene_names(session: Session, location: str, npc: str) -> set[str]:
    """Proper names in the scene: capitalized words inside a sentence of the last messages, and the location name.

    Sentence-initial words are left out because any word is capitalized there; the NPC's own name is
    left out because it appears in nearly every memory of the NPC.
    """
    names = {word for word in re.findall(r"\w+", location) if word[0].isupper()}
    for message in session.messages[-RELEVANCE_MESSAGES:]:
        if not message.in_story:
            continue
        for clause in re.split(r"[.!?…:;«»\"“”—\n]+", message.content):
            names.update(word for word in re.findall(r"\w+", clause)[1:] if word[0].isupper())
    return names - set(re.findall(r"\w+", npc))


@dataclass(frozen=True)
class SceneFocus:
    """Who and what the scene is about: proper names of the last messages and aliases of the people present."""

    names: set[str]
    aliases: re.Pattern[str] | None

    def mentions(self, text: str) -> bool:
        return bool(self.names & set(re.findall(r"\w+", text)) or (self.aliases and self.aliases.search(plain(text))))


def scene_focus(
    project: Project, session: Session, location: str, npc: str = "", character: Slug | None = None,
    *, people: list[PersonView] | None = None,
) -> SceneFocus:
    if people is None:
        people = campaign_people(project, session.world, read_aliases(project, session.world, session.campaign))
    recent = [location, *(message.content for message in session.messages[-RELEVANCE_MESSAGES:] if message.in_story)]
    keys = present_aliases(people, recent, session.player, character)
    other_cast = set(session.characters) - {character}
    for person in people:
        if person.card and person.card.kind == "characters" and person.card.id in other_cast:
            keys.extend(name_key(alias) for alias in person.aliases)
    return SceneFocus(scene_names(session, location, npc), alias_pattern(keys))


def fill_budget[T](candidates: list[T], render: Callable[[list[T]], str], budget: int) -> list[T]:
    """The candidates, taken in order of priority, that still fit the budget once rendered together."""
    chosen: list[T] = []
    for candidate in candidates:
        if estimate_tokens([{"role": "system", "content": render([*chosen, candidate])}]) <= budget:
            chosen.append(candidate)
    return chosen


ContextItem = ProfileVersion | MemoryEntry | str


@dataclass(frozen=True)
class CharacterContext:
    name: str
    profile: list[ProfileVersion]
    memories: list[MemoryEntry]
    notes: str | None
    focus: SceneFocus

    def rank(self, item: ContextItem) -> int:
        if isinstance(item, str) or (isinstance(item, ProfileVersion) and item.person is None):
            return 0
        if isinstance(item, ProfileVersion):
            return 1 if self.focus.mentions(item.person) else 3
        if item.pinned:
            return 1
        return 2 if self.focus.mentions(item.text) else 4

    def candidates(self) -> list[ContextItem]:
        items: list[ContextItem] = [*self.profile, *reversed(self.memories)]
        return [*items, self.notes] if self.notes else items

    def render(self, items: list[ContextItem]) -> str:
        ids = {item.id for item in items if not isinstance(item, str)}
        sections = []
        if ids:
            sections.append(memory_markdown(
                self.name, [version for version in self.profile if version.id in ids],
                [entry for entry in self.memories if entry.id in ids],
            ))
        if self.notes and self.notes in items:
            sections.append(f"# Appunti su {self.name}\n\n{self.notes}")
        return "\n\n".join(sections)


def memory_context(project: Project, session: Session, budget: int) -> str:
    """Choose from all present NPCs' distinct archives under one context budget."""
    if not session.characters:
        return ""
    location = ", ".join(project.scene_location_names(session))
    people = campaign_people(project, session.world, read_aliases(project, session.world, session.campaign))
    contexts = []
    for character in session.present_characters():
        try:
            npc = project.npc_name(session, character)
            archive = read_archive(project, session, character)
            notes = project.character_notes(session, character).memories
        except (OSError, ProjectDataError) as error:
            logger.warning("Could not load memories for %s in scene %s. %s", character, session.id, error)
            continue
        remembered = [entry for entry in archive.entries if entry.status == "approved" and not faded(entry, session.date)]
        contexts.append(CharacterContext(
            npc, current_profile(archive), remembered, notes,
            scene_focus(project, session, location, npc, character, people=people),
        ))

    candidates = [sorted(context.candidates(), key=context.rank) for context in contexts]
    required: list[tuple[int, ContextItem]] = []
    if len(contexts) == 1:
        # The solo prompt has always included the current profile and handwritten notes in full.
        required = [(0, item) for item in candidates[0] if contexts[0].rank(item) == 0]
        candidates[0] = [item for item in candidates[0] if contexts[0].rank(item) != 0]

    def render(items: list[tuple[int, ContextItem]]) -> str:
        selected = [*required, *items]
        sections = [context.render([item for owner, item in selected if owner == index])
                    for index, context in enumerate(contexts)]
        return "\n\n".join(section for section in sections if section)

    # Interleave candidates of equal priority, so a long archive cannot take every slot in a priority tier.
    interleaved = [(owner, item) for row in zip_longest(*candidates) for owner, item in enumerate(row)
                   if item is not None]
    interleaved.sort(key=lambda pair: contexts[pair[0]].rank(pair[1]))
    return render(fill_budget(interleaved, render, budget))


def analysis_messages(
    session: Session, npc: str, known: list[MemoryEntry], start: int, end: int, carry: int,
    *, instructions: str, player_name: str, location: str = "", others: list[str] | None = None,
    npc_intro: str = "", exit_message: int | None = None, player_reputation: str = "",
) -> list[ChatMessage]:
    transcript = [
        {"message_number": index + 1, "ruolo": ROLE_LABELS.get(message.role, message.role), "content": message.content}
        for index, message in enumerate(session.messages[carry:end], start=carry)
        if message.in_story
    ]
    known_text = [entry.text for entry in known[-RECENT_MEMORY_LIMIT:]]
    sources = {
        "png": npc,
        "chi_e_il_png": npc_intro,
        **({"esce_al_messaggio": exit_message} if exit_message and start < exit_message <= end else {}),
        "personaggio_del_giocatore": player_name,
        **({"reputazione_del_giocatore": player_reputation} if player_reputation else {}),
        "luogo_della_scena": location,
        "altri_png_presenti": others or [],
        "ricordi_noti": known_text,
        "numeri_validi_per_evidence": narrator_message_numbers(session, start, end),
        "raccordo": [message for message in transcript if message["message_number"] <= start],
        "nuovi_messaggi": [message for message in transcript if message["message_number"] > start],
    }
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]


def narrator_message_numbers(session: Session, start: int, end: int) -> list[int]:
    return [index + 1 for index in range(start, end) if session.messages[index].narrated]


def unused_player_names(
    project: Project, session: Session, player_name: str, start: int, end: int, known: list[MemoryEntry],
) -> re.Pattern[str] | None:
    """Other player-card names unsupported by the transcript or the NPC's approved memories."""
    other_names = {name_key(entry.name) for entry in project.cast(session.world, "players") if entry.id != session.player}
    if not other_names:
        return None
    aliases = read_aliases(project, session.world, session.campaign)
    current = player_alias_keys(aliases, session.player, player_name)
    observed = " ".join([
        *current,
        *(name_key(message.content) for message in session.messages[start:end] if message.in_story),
        *(name_key(entry.text) for entry in known if entry.status == "approved"),
    ])
    unused = []
    for name in sorted(other_names - current):
        pattern = alias_pattern([name])
        if pattern and not pattern.search(observed):
            unused.append(name)
    return alias_pattern(unused)


def comparable(text: str) -> tuple[str, list[int]]:
    """Reduce text to words and punctuation, ignoring Markdown emphasis, double quotes, case and spacing.

    Also return, for each character of the result, its position in the original text.
    """
    chars: list[str] = []
    positions: list[int] = []
    for position, original in enumerate(text):
        for char in normalize("NFKC", original).translate(QUOTE_MARKS).casefold():
            if char in '*_"' or char.isspace():
                char = " "
                if not chars or chars[-1] == " ":
                    continue
            chars.append(char)
            positions.append(position)
    if chars and chars[-1] == " ":
        chars.pop()
        positions.pop()
    return "".join(chars), positions


def locate_quote(quote: str, content: str) -> str | None:
    """Return the passage of content that the quote reproduces, or None when it does not appear.

    A long quote may also match a passage that is nearly identical, and the passage of the transcript is returned.
    """
    core = re.sub(r"^\W+|\W+$", "", comparable(quote)[0])
    text, positions = comparable(content)
    if len(core) < 8:
        return None
    found = text.find(core)
    length = len(core)
    if found < 0 and length >= FUZZY_QUOTE_LENGTH:
        block = SequenceMatcher(None, core, text, autojunk=False).find_longest_match(0, length, 0, len(text))
        found = max(0, block.b - block.a)
        length = min(length, len(text) - found)
        if SequenceMatcher(None, core, text[found:found + length], autojunk=False).ratio() < FUZZY_QUOTE_SIMILARITY:
            found = -1
    if found < 0:
        return None
    return content[positions[found]:positions[found + length - 1] + 1]


def rewrite_entry(memory: MemoryEntry, text: str, source: str, voice: MemoryVoice = "third") -> MemoryEntry:
    """A clearer wording of an approved memory, proposed as a merge of that memory alone, in the given voice."""
    return memory.model_copy(update={
        "id": memory_id(f"{memory.id} {text} {source}"), "text": text, "source": source, "origin": "merge",
        "merged_from": [memory.id], "status": "pending", "pinned": False, "proposed_text": None,
        "archive_reason": None, "voice": voice,
    })


def memory_id(text: str) -> str:
    """The same id for memories that differ only in case, spacing and punctuation."""
    key = " ".join(re.findall(r"\w+", normalize("NFKC", text).casefold()))
    return sha256(key.encode("utf-8")).hexdigest()


def validate_proposal(
    proposal: MemoryProposal, session: Session, npc: str, start: int, end: int, *, collecting: bool = False,
) -> MemoryEntry:
    """The memory a proposal gives once its evidence checks out.

    A failed heuristic check rejects the proposal; while collecting training data it flags the memory instead.
    """
    flagged_by: str | None = None

    def heuristic(error: HeuristicMemory) -> None:
        nonlocal flagged_by
        if not collecting:
            raise error
        flagged_by = flagged_by or error.check

    name = rf"(?<!\w){re.escape(npc)}(?!\w)"
    not_known = name + (
        r"\s+(?:non\s+(?:(?:ha|aveva)\s+)?(?:sent\w*|ud\w*|conosc\w*|sa\b|sap\w*|"
        r"ved\w*|vist\w*|apprend\w*|appres\w*)|(?:è|era)\s+(?:assente|ignar\w*)|"
        r"resta\s+all['’]oscuro|(?:did not|didn['’]t|does not|doesn['’]t)\s+(?:hear|see|know|learn|notice)\b|"
        r"(?:has not|hasn['’]t|had not|hadn['’]t)\s+(?:heard|seen|known|learned|learnt|noticed)\b|"
        r"(?:is|was|remains?|remained)\s+(?:absent|unaware)\b)"
    )
    if SECOND_PERSON.search(proposal.text):
        heuristic(HeuristicMemory(
            "Il ricordo si rivolge al giocatore in seconda persona.",
            "Al posto di tu, te o ti usa il nome del personaggio del giocatore o una breve descrizione.",
            check="second_person",
        ))
    if NARRATOR_SOURCE.search(proposal.source):
        heuristic(HeuristicMemory(
            "La fonte deve dire come il PNG ha appreso il fatto, senza il narratore.",
            "In source scrivi come il PNG ha saputo il fatto, per esempio «vissuto in prima persona» o «detto da Milo».",
            check="narrator_source",
        ))
    if len(proposal.evidence) != 1:
        raise UnverifiedMemory(
            "Ogni ricordo proposto deve avere una sola citazione che lo giustifichi.", check="evidence_count",
        )
    evidence = proposal.evidence[0]
    index = evidence.message_number - 1
    if not start <= index < end or not session.messages[index].narrated:
        raise UnverifiedMemory(
            "Il modello Memoria ha citato un messaggio fuori dai nuovi turni del narratore.", check="message_range",
        )
    found = find_quote(session, evidence.message_number, evidence.quote, start, end)
    if found is None:
        raise UnverifiedMemory(
            "Il modello Memoria ha citato un passaggio che non coincide con la trascrizione.", check="quote_mismatch",
        )
    index, passage = found
    content = session.messages[index].content
    if re.search(not_known, passage, re.IGNORECASE):
        heuristic(UnsupportedMemory(
            f"La citazione afferma che {npc} non conosce il fatto.",
            f"Ricorda solo ciò che {npc} ha percepito o vissuto.",
            check="not_known",
        ))
    if copies_words(proposal.text, content):
        heuristic(HeuristicMemory(
            "Il ricordo ricopia la narrazione invece di riassumere il fatto.",
            "In text riassumi il fatto con parole nuove, in una frase breve al passato prossimo.",
            check="copied_words",
        ))
    return MemoryEntry(
        text=proposal.text,
        source=proposal.source,
        intensity=proposal.intensity,
        evidence=[MemoryEvidence(message_number=index + 1, quote=passage[:STORED_QUOTE_LENGTH])],
        id=memory_id(proposal.text),
        session=session.id,
        message_numbers=[index + 1],
        story_date=session.date_at(index + 1),
        flagged_by=flagged_by,
    )


def find_quote(session: Session, number: int, quote: str, start: int, end: int) -> tuple[int, str] | None:
    """The index of the narrator message that a quote reproduces, with the passage found there.

    The indicated message comes first; the other new narrator messages follow, because the model sometimes
    gives the number of a nearby one.
    """
    first = number - 1
    others = [index for index in range(start, end) if index != first and session.messages[index].narrated]
    for index in [first, *others]:
        passage = locate_quote(quote, session.messages[index].content)
        if passage is not None:
            return index, passage
    return None


def copied_source(entry: MemoryEntry, session: Session) -> bool:
    """Whether the source is a piece of narration: in parentheses, naming a message or found in the quoted message."""
    source = entry.source.strip()
    if (source.startswith("(") and source.endswith(")")) or re.search(r"\d|messagg|message", source, re.IGNORECASE):
        return True
    return any(locate_quote(source, session.messages[number - 1].content) for number in entry.message_numbers)


def plain_source(entry: MemoryEntry, session: Session, language: Language) -> None:
    """Replace a source copied from the narration, or naming a message, with the firsthand source."""
    if copied_source(entry, session):
        entry.source = FIRSTHAND[language]


def copies_words(text: str, passage: str) -> bool:
    """Whether the text repeats COPIED_WORDS or more consecutive words of the passage."""
    words = re.findall(r"\w+", text.casefold())
    quoted = " ".join(re.findall(r"\w+", passage.casefold()))
    runs = (" ".join(words[first:first + COPIED_WORDS]) for first in range(len(words) - COPIED_WORDS + 1))
    return any(f" {run} " in f" {quoted} " for run in runs)


@dataclass(frozen=True)
class BatchResult:
    end: int
    additions: list[MemoryEntry]
    rejected: int


def analyze(
    session: Session, npc: str, state: MemoryState, stop: int, profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], log: MemoryLog,
    *, instructions: str, player_name: str, location: str, others: list[str] | None = None, joined_at: int = 0,
    unused_players: re.Pattern[str] | None = None, npc_intro: str = "", exit_message: int | None = None,
    player_reputation: str = "", collecting: bool = False,
) -> Iterator[BatchResult]:
    """Analyze the unreviewed turns batch by batch, yielding each result so it can be saved at once."""
    start = max(joined_at, state.analyzed_messages)
    boundaries = [*cut_points(session.messages, start, stop), stop]
    additions: list[MemoryEntry] = []
    known_ids = {entry.id for entry in state.entries}
    known_entries = [entry for entry in state.entries if entry.status in ("approved", "pending")]
    max_prompt = profile.options.num_ctx - profile.options.num_predict - CORRECTION_RESERVE
    carry = max(joined_at, start - MEMORY_CARRY_MESSAGES)
    batch_end = start
    request = partial(
        analysis_messages, session, npc, instructions=instructions, player_name=player_name, location=location,
        others=others, npc_intro=npc_intro, exit_message=exit_message, player_reputation=player_reputation,
    )
    for end in boundaries:
        if end <= start:
            continue
        known = known_entries[-RECENT_MEMORY_LIMIT:] + additions[-RECENT_MEMORY_LIMIT:]
        messages = request(known, start, end, carry)
        if estimate_tokens(messages) > min(MAX_BATCH_TOKENS, max_prompt) and batch_end > start:
            batch = extract(
                profile, provider_factory, session, npc, request(known, start, batch_end, carry), start, batch_end,
                carry, known_ids, log, unused_players=unused_players, collecting=collecting,
            )
            additions.extend(batch.additions)
            yield batch
            carry, start = max(joined_at, batch_end - MEMORY_CARRY_MESSAGES), batch_end
            known = known_entries[-RECENT_MEMORY_LIMIT:] + additions[-RECENT_MEMORY_LIMIT:]
            messages = request(known, start, end, carry)
        if estimate_tokens(messages) > max_prompt and carry < start:
            carry = start
            messages = request(known, start, end, carry)
        if estimate_tokens(messages) > max_prompt:
            raise AppError("error.memory_profile.context_too_small", status_code=422)
        batch_end = end
    known = known_entries[-RECENT_MEMORY_LIMIT:] + additions[-RECENT_MEMORY_LIMIT:]
    yield extract(
        profile, provider_factory, session, npc, request(known, start, batch_end, carry), start, batch_end, carry,
        known_ids, log, unused_players=unused_players, collecting=collecting,
    )


def recall_messages(
    session: Session, npc: str, known: list[MemoryEntry], start: int, end: int, carry: int,
    *, instructions: str, player_name: str, location: str = "", others: list[str] | None = None,
    npc_intro: str = "", exit_message: int | None = None, player_reputation: str = "",
) -> list[ChatMessage]:
    """The first-person request: the NPC recalls the messages of its presence, with the earlier ones as context.

    The player's messages are labelled with the player character's name, so that their «I» is not taken for the NPC's.
    """
    roles = {**ROLE_LABELS, "user": f"{ROLE_LABELS['user']} ({player_name})"}
    transcript = [
        {"message_number": index + 1, "ruolo": roles.get(message.role, message.role), "content": message.content}
        for index, message in enumerate(session.messages[carry:end], start=carry)
        if message.in_story
    ]
    sources = {
        "tu_sei": npc,
        "chi_sei": npc_intro,
        "personaggio_del_giocatore": player_name,
        **({"reputazione_del_giocatore": player_reputation} if player_reputation else {}),
        "luogo": location,
        "altri_presenti": others or [],
        "ricordi_che_hai_già": [entry.text for entry in known[-RECENT_MEMORY_LIMIT:]],
        **({"esci_al_messaggio": exit_message} if exit_message and start < exit_message <= end else {}),
        "prima": [message for message in transcript if message["message_number"] <= start],
        "scena": [message for message in transcript if message["message_number"] > start],
    }
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]


def story_message_numbers(session: Session, start: int, end: int) -> list[int]:
    return [index + 1 for index in range(start, end) if session.messages[index].in_story]


def recalled_entry(
    memory: RecalledMemory, session: Session, index: int, language: Language,
    unused_players: re.Pattern[str] | None,
) -> MemoryEntry:
    """The pending memory of a recollection; the heuristic checks only flag it, as warnings for the review."""
    content = session.messages[index].content
    checks = [
        ("second_person", SECOND_PERSON.search(memory.ricordo)),
        ("copied_words", copies_words(memory.ricordo, content)),
        ("unused_player", unused_players and unused_players.search(name_key(memory.ricordo))),
    ]
    excerpt = content.strip()[:STORED_QUOTE_LENGTH]
    return MemoryEntry(
        id=memory_id(memory.ricordo), text=memory.ricordo, source=FIRSTHAND[language], intensity=memory.intensita,
        evidence=[MemoryEvidence(message_number=index + 1, quote=excerpt)] if len(excerpt) >= 8 else [],
        session=session.id, message_numbers=[index + 1], story_date=session.date_at(index + 1),
        flagged_by=next((check for check, failed in checks if failed), None), voice="first",
    )


def recall_batch(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider], session: Session,
    messages: list[ChatMessage], start: int, end: int, carry: int, known_ids: set[str], log: MemoryLog,
    *, language: Language, unused_players: re.Pattern[str] | None = None,
) -> BatchResult:
    """Ask the NPC to recall the messages, keeping each memory whose message lies within them."""
    numbers = story_message_numbers(session, start, end)
    if not numbers:
        return BatchResult(end=end, additions=[], rejected=0)
    schema = deepcopy(RECALL_SCHEMA)
    schema["$defs"]["RecalledMemory"]["properties"]["messaggio"]["enum"] = numbers
    result = generate_with_output_retry(profile, provider_factory, messages, schema=schema)
    outcomes: list[dict[str, Any]] = []
    additions: list[MemoryEntry] = []
    rejected = 0
    try:
        if result.done_reason == "length":
            raise ProviderError("error.memory_profile.truncated")
        try:
            recollection = Recollection.model_validate_json(result.content)
        except ValidationError as error:
            raise ProviderError(UNREADABLE_ANALYSIS) from error
        for memory in recollection.ricordi:
            outcome: dict[str, Any] = {"id": memory_id(memory.ricordo), "text": memory.ricordo}
            index = memory.messaggio - 1
            if not start <= index < end or not session.messages[index].in_story:
                rejected += 1
                outcomes.append({**outcome, "outcome": "rejected", "check": "message_range"})
                continue
            entry = recalled_entry(memory, session, index, language, unused_players)
            if entry.id in known_ids:
                outcomes.append({**outcome, "outcome": "known"})
                continue
            known_ids.add(entry.id)
            additions.append(entry)
            outcomes.append({**outcome, **({"outcome": "flagged", "check": entry.flagged_by} if entry.flagged_by
                                           else {"outcome": "accepted"})})
        return BatchResult(end=end, additions=additions, rejected=rejected)
    finally:
        log({
            "messages": [start + 1, end], "context_from": carry + 1, "attempt": 1, "done_reason": result.done_reason,
            "response": result.content, "proposals": outcomes, "prompt": messages, "schema": schema,
        })


def recall(
    session: Session, npc: str, state: MemoryState, stop: int, profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], log: MemoryLog,
    *, instructions: str, player_name: str, location: str, language: Language, others: list[str] | None = None,
    joined_at: int = 0, unused_players: re.Pattern[str] | None = None, npc_intro: str = "",
    exit_message: int | None = None, player_reputation: str = "",
) -> Iterator[BatchResult]:
    """Recall the unreviewed part of the NPC's presence at once, split at turn boundaries only when it does not fit."""
    start = max(joined_at, state.analyzed_messages)
    known_ids = {entry.id for entry in state.entries}
    known_entries = [entry for entry in state.entries if entry.status in ("approved", "pending")]
    additions: list[MemoryEntry] = []
    max_prompt = profile.options.num_ctx - profile.options.num_predict
    request = partial(
        recall_messages, session, npc, instructions=instructions, player_name=player_name, location=location,
        others=others, npc_intro=npc_intro, exit_message=exit_message, player_reputation=player_reputation,
    )

    def carry_from(first: int) -> int:
        return max(joined_at, first - MEMORY_CARRY_MESSAGES)

    def batch(first: int, last: int) -> BatchResult:
        known = known_entries + additions
        result = recall_batch(
            profile, provider_factory, session, request(known, first, last, carry_from(first)), first, last,
            carry_from(first), known_ids, log, language=language, unused_players=unused_players,
        )
        additions.extend(result.additions)
        return result

    batch_start = batch_end = start
    for end in [*cut_points(session.messages, start, stop), stop]:
        if end <= batch_end:
            continue
        if estimate_tokens(request(known_entries + additions, batch_start, end, carry_from(batch_start))) > max_prompt:
            if batch_end == batch_start:
                raise AppError("error.memory_profile.context_too_small", status_code=422)
            yield batch(batch_start, batch_end)
            batch_start = batch_end
            if estimate_tokens(request(known_entries + additions, batch_start, end, carry_from(batch_start))) > max_prompt:
                raise AppError("error.memory_profile.context_too_small", status_code=422)
        batch_end = end
    yield batch(batch_start, batch_end)


def extract(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider], session: Session, npc: str,
    messages: list[ChatMessage], start: int, end: int, carry: int, known_ids: set[str], log: MemoryLog,
    *, unused_players: re.Pattern[str] | None = None, collecting: bool = False,
) -> BatchResult:
    numbers = narrator_message_numbers(session, start, end)
    if not numbers:
        return BatchResult(end=end, additions=[], rejected=0)
    schema = deepcopy(ANALYSIS_SCHEMA)
    schema["properties"]["proposals"]["maxItems"] = COLLECTION_MAX_PROPOSALS if collecting else MAX_PROPOSALS
    schema["$defs"]["MemoryProposal"]["properties"]["evidence"]["maxItems"] = 1
    schema["$defs"]["MemoryEvidence"]["properties"]["message_number"]["enum"] = numbers

    def batch_log(record: dict[str, Any]) -> None:
        log({"messages": [start + 1, end], "context_from": carry + 1, **record})

    entries, rejections = verified_entries(
        profile, provider_factory, messages, schema, session, npc, start, end, batch_log, 1, unused_players=unused_players,
        collecting=collecting, known_ids=known_ids,
    )
    if not entries and rejections:
        issue = next((error for error in rejections if not isinstance(error, UnsupportedMemory)), rejections[0])
        correction = (
            f"\nUn tentativo ha prodotto questo errore: {issue} {issue.correction} "
            'Se i nuovi messaggi non contengono un episodio da ricordare, restituisci {"proposals":[]}.'
        )
        retry = [{"role": "system", "content": messages[0]["content"] + correction}, messages[1]]
        entries, remaining = verified_entries(
            profile, provider_factory, retry, schema, session, npc, start, end, batch_log, 2,
            unused_players=unused_players, collecting=collecting, known_ids=known_ids,
        )
        if entries or remaining:
            rejections = remaining
    additions = []
    for entry in entries:
        if entry.id not in known_ids:
            additions.append(entry)
            known_ids.add(entry.id)
    return BatchResult(end=end, additions=additions, rejected=len(rejections))


def verified_entries(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider],
    messages: list[ChatMessage], schema: dict,
    session: Session, npc: str, start: int, end: int, log: MemoryLog, attempt: int,
    *, unused_players: re.Pattern[str] | None = None, collecting: bool = False, known_ids: Collection[str] = (),
) -> tuple[list[MemoryEntry], list[UnverifiedMemory]]:
    """Return the proposals whose evidence checks out and the errors of those rejected.

    While collecting training data, proposals that fail only heuristic checks are returned flagged, and those past
    MAX_PROPOSALS are flagged with proposal_limit. The log marks as known the proposals that repeat a memory already
    in the archive, which the caller drops.
    """
    result = generate_with_output_retry(profile, provider_factory, messages, schema=schema)
    outcomes: list[dict[str, Any]] = []
    try:
        if result.done_reason == "length":
            raise ProviderError("error.memory_profile.truncated")
        try:
            analysis = MemoryAnalysis.model_validate_json(result.content)
        except ValidationError as error:
            if attempt > 1:
                raise ProviderError(UNREADABLE_ANALYSIS) from error
            return [], [UnverifiedMemory("Il modello Memoria non ha restituito proposte leggibili.", check="unreadable")]
        entries: list[MemoryEntry] = []
        rejections: list[UnverifiedMemory] = []
        for position, proposal in enumerate(analysis.proposals):
            outcome: dict[str, Any] = {"id": memory_id(proposal.text), "text": proposal.text}
            try:
                flags = []
                if unused_players and unused_players.search(name_key(f"{proposal.text} {proposal.source}")):
                    unused = HeuristicMemory(
                        "Il ricordo nomina un altro personaggio giocante senza riscontro nella scena.",
                        "Usa solo i nomi attestati nei messaggi o nei ricordi.",
                        check="unused_player",
                    )
                    if not collecting:
                        raise unused
                    flags.append(unused.check)
                entry = validate_proposal(proposal, session, npc, start, end, collecting=collecting)
                if entry.flagged_by:
                    flags.append(entry.flagged_by)
                if position >= MAX_PROPOSALS:
                    flags.append("proposal_limit")
                entry.flagged_by = flags[0] if flags else None
                entries.append(entry)
                if entry.id in known_ids:
                    outcomes.append({**outcome, "outcome": "known"})
                elif entry.flagged_by:
                    outcomes.append({**outcome, "outcome": "flagged", "check": entry.flagged_by})
                else:
                    outcomes.append({**outcome, "outcome": "accepted"})
            except UnverifiedMemory as error:
                rejections.append(error)
                outcomes.append({**outcome, "outcome": "rejected", "check": error.check, "reason": str(error)})
        return entries, rejections
    finally:
        log({
            "attempt": attempt, "done_reason": result.done_reason, "response": result.content, "proposals": outcomes,
            "prompt": messages, "schema": schema,
        })


@dataclass(frozen=True)
class Unification[T, M]:
    """The items numbered for the model, from 1, with the first new one, and the repetitions it found."""

    items: list[T]
    first_new: int
    reply: M
    record: dict[str, Any]


def ask_repetitions[T, M: BaseModel](
    project: Project, provider_factory: Callable[[GameProfile], ChatProvider], profile: GameProfile,
    collection: list[T], new_ids: set[str],
    instructions: str, subject: dict[str, str], schema: dict, model: type[M], record: dict[str, Any],
    *, describe: Callable[[T], dict[str, Any]] | None = None, collecting: bool = False,
) -> Unification[T, M] | None:
    """Ask which new pending items repeat an earlier one, pending or approved, among the most recent.

    Return None when there is nothing to compare or the model fails: the items then stay as they are.
    """
    earlier = [item for item in collection if item.id not in new_ids and item.status in ("pending", "approved")]
    new = [item for item in collection if item.id in new_ids and item.status == "pending"]
    items = earlier[-UNIFY_LIMIT:] + new
    if not new or len(items) < 2:
        return None
    first_new = len(items) - len(new) + 1
    descriptions = [describe(item) if describe else {"testo": item.text} for item in items]
    messages = unification_messages(instructions, subject, descriptions, first_new)
    try:
        reply, record = ask_structured(
            project, provider_factory, profile, messages, schema, model, record, collecting=collecting,
        )
    except AppError:
        return None
    return Unification(items, first_new, reply, record)


def unification_messages(
    instructions: str, subject: dict[str, str], items: list[dict[str, Any]], first_new: int,
) -> list[ChatMessage]:
    sources = {
        **subject,
        "primo_nuovo": first_new,
        "voci": [{"numero": number, **item} for number, item in enumerate(items, start=1)],
    }
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]


def check_repetitions(repetitions: list[Repetition], count: int, first_new: int) -> list[str | None]:
    """The reason to reject each repetition, or None when its numbers can be applied."""
    used: set[int] = set()
    reasons: list[str | None] = []
    for repetition in repetitions:
        numbers = {repetition.nuovo, repetition.precedente}
        if not first_new <= repetition.nuovo <= count or repetition.precedente >= repetition.nuovo:
            reasons.append("Numeri non validi.")
        elif used & numbers:
            reasons.append("Voce già usata in un'altra indicazione.")
        else:
            used |= numbers
            reasons.append(None)
    return reasons


def unify_memories(
    project: Project, session: Session, npc: str, new_ids: set[str], profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], character: Slug | None = None,
    *, player_name: str, language: Language, unused_players: re.Pattern[str] | None = None, collecting: bool = False,
    voice: MemoryVoice = "third",
) -> int:
    """Discard or join the new proposals that repeat an earlier memory, and return how many were discarded.

    When the model fails, the proposals stay as the analysis produced them. While collecting training data, each
    discard or join is a review event made by the app.
    """
    with ARCHIVE_LOCK:
        archive = read_archive(project, session, character)
    scene_numbers: dict[str, int] = {}

    def describe(entry: MemoryEntry) -> dict[str, Any]:
        item: dict[str, Any] = {"testo": entry.text}
        if entry.origin in ("scene", "manual") and entry.message_numbers:
            item["scena"] = scene_numbers.setdefault(entry.session, len(scene_numbers) + 1)
            item["messaggi"] = entry.message_numbers
        return item

    unification = ask_repetitions(
        project, provider_factory, profile, archive.entries, new_ids,
        f"{UNIFY_INSTRUCTIONS}\n{memory_style(project, language, voice)}", {"png": npc, "personaggio_del_giocatore": player_name},
        UNIFY_SCHEMA, MemoryUnification, {"task": "unify", "session": session.id, "npc": npc, "character": character},
        describe=describe, collecting=collecting,
    )
    if unification is None:
        return 0
    items = unification.items
    discarded = 0
    outcomes: list[dict[str, Any]] = []
    app_events: list[dict[str, Any]] = []
    with ARCHIVE_LOCK:
        latest = read_archive(project, session, character)
        by_id = {entry.id: entry for entry in latest.entries}
        reasons = check_repetitions(unification.reply.ripetizioni, len(items), unification.first_new)
        for repetition, reason in zip(unification.reply.ripetizioni, reasons):
            if reason is None:
                original, target = items[repetition.nuovo - 1], items[repetition.precedente - 1]
                proposal, earlier_entry = by_id.get(original.id), by_id.get(target.id)
                if (not proposal or not earlier_entry or proposal.status != "pending" or earlier_entry.status != target.status
                        or not proposal.matches_content(original) or not earlier_entry.matches_content(target)):
                    reason = "La voce è cambiata nel frattempo."
                elif proposal.edited_by_hand or (
                    repetition.esito == "integrazione" and earlier_entry.status == "pending" and earlier_entry.edited_by_hand
                ):
                    reason = "Una proposta è stata modificata a mano."
                elif repetition.esito == "integrazione" and not (repetition.testo and repetition.fonte):
                    reason = "Integrazione senza testo o fonte."
                elif repetition.esito == "integrazione" and earlier_entry.pinned:
                    reason = "Il ricordo precedente è fissato."
                elif (repetition.esito == "integrazione" and earlier_entry.status == "pending"
                        and earlier_entry.session != proposal.session and (proposal.evidence or proposal.message_numbers)):
                    reason = "Le proposte in sospeso hanno riscontri in scene diverse."
                elif repetition.esito == "integrazione" and unused_players:
                    old_names = set(unused_players.findall(name_key(
                        f"{proposal.text} {proposal.source} {earlier_entry.text} {earlier_entry.source}",
                    )))
                    new_names = set(unused_players.findall(name_key(f"{repetition.testo} {repetition.fonte}")))
                    if new_names - old_names:
                        reason = "L'integrazione introduce un altro personaggio giocante."
            if reason:
                outcomes.append({"numbers": [repetition.nuovo, repetition.precedente], "outcome": "rejected", "reason": reason})
                continue
            if collecting:
                app_events.append({
                    "entry_id": proposal.id, "decision": "dismissed" if repetition.esito == "duplicato" else "edited",
                    "reason": "duplicate" if repetition.esito == "duplicato" else "integration",
                    "target": earlier_entry.id, "text": repetition.testo,
                })
            if repetition.esito == "duplicato":
                proposal.status = "dismissed"
                discarded += 1
            elif earlier_entry.status == "pending":
                earlier_entry.proposed_text = earlier_entry.proposed_text or earlier_entry.text
                earlier_entry.text, earlier_entry.source = repetition.testo, repetition.fonte
                earlier_entry.voice = voice
                quotes = earlier_entry.evidence + proposal.evidence
                if earlier_entry.session == proposal.session:
                    quotes = list({(evidence.message_number, evidence.quote): evidence for evidence in quotes}.values())
                earlier_entry.evidence = quotes[:3]
                earlier_entry.message_numbers = sorted({*earlier_entry.message_numbers, *proposal.message_numbers})
                for field, value in joined_traits([earlier_entry, proposal]).items():
                    setattr(earlier_entry, field, value)
                plain_source(earlier_entry, session, language)
                proposal.status = "dismissed"
                discarded += 1
            else:
                proposal.proposed_text = proposal.proposed_text or proposal.text
                proposal.text, proposal.source = repetition.testo, repetition.fonte
                proposal.voice = voice
                proposal.merged_from = [earlier_entry.id]
                for field, value in joined_traits([earlier_entry, proposal]).items():
                    setattr(proposal, field, value)
                plain_source(proposal, session, language)
            outcomes.append({"numbers": [repetition.nuovo, repetition.precedente], "kind": repetition.esito,
                             "outcome": "accepted"})
        if any(outcome["outcome"] == "accepted" for outcome in outcomes):
            save_archive(project, session, latest, character)
    record_analysis(project, {**unification.record, "proposals": outcomes}, collecting=collecting)
    for event in app_events:
        append_review(project, session=session.id, character=character, by="app", **event)
    return discarded


def analyze_scene_memories(
    project: Project, session_id: Slug, profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider],
    *, language: Language, character: Slug | None = None, message_limit: int | None = None, collecting: bool = False,
    voice: MemoryVoice = "third",
) -> MemoryAnalysisResult:
    """Analyze the scene turns not yet reviewed for the NPC's memories, saving after each batch.

    In the first voice the NPC recalls its whole presence in the first person; otherwise the model analyzes the
    turns from outside, batch by batch. While collecting training data, each attempt also goes to the training
    proposals with its full prompt.
    """
    session = project.read(session_id)
    character = scene_character(session, character)
    if character is None:
        return MemoryAnalysisResult()
    joined_at = session.character_starts.get(character, 0)
    key = ("memory-analysis", session_id, character)
    with CLAIMS.claim(key, session.campaign, "error.memories.analysis_running"):
        with ARCHIVE_LOCK:
            state = read_memories(project, session, character)
        end = len(session.messages) if message_limit is None else min(message_limit, len(session.messages))
        end = min(end, session.character_exits.get(character, end))
        stop = next((index for index in range(end, joined_at, -1)
                     if session.messages[index - 1].role == "assistant"), joined_at)
        if stop <= max(joined_at, state.analyzed_messages):
            return MemoryAnalysisResult(**state.model_dump())
        npc = project.npc_name(session, character)
        player_name = project.player_name(session)
        try:
            location = " › ".join(project.scene_location_names(session))
        except FileNotFoundError:
            location = session.location or ""
        others = [
            project.npc_name(session, other) for other in session.characters
            if other != character and session.character_starts.get(other, 0) < stop
            and session.character_exits.get(other, stop) > joined_at
        ]
        instructions = memory_instructions(project, language, voice)
        unused_players = unused_player_names(project, session, player_name, joined_at, stop, state.entries)

        def log(record: dict[str, Any]) -> None:
            header = {"time": datetime.now(UTC).isoformat(timespec="seconds"), "session": session_id,
                      "npc": npc, "model": profile.model, **({"voice": voice} if voice == "first" else {})}
            prompt, schema = record.pop("prompt", None), record.pop("schema", None)
            append_memory_log(project, {**header, **record})
            if collecting:
                append_proposals(project, {
                    **header, "character": character, "instructions_hash": instructions_hash(instructions),
                    **record, "prompt": prompt, "schema": schema,
                })

        checkpoint = state.analyzed_messages
        rejected = 0
        added: set[str] = set()
        shared = {
            "instructions": instructions, "player_name": player_name, "location": location, "others": others,
            "joined_at": joined_at, "unused_players": unused_players,
            "exit_message": session.character_exits.get(character),
            "player_reputation": project.player_reputation(session.world, session.player),
            "npc_intro": intro(without_title(project.card(session.world, "characters", character))),
        }
        batches = (
            recall(session, npc, state, stop, profile, provider_factory, log, language=language, **shared)
            if voice == "first"
            else analyze(session, npc, state, stop, profile, provider_factory, log, collecting=collecting, **shared)
        )
        for batch in batches:
            with ARCHIVE_LOCK:
                latest = project.read(session_id)
                if (
                    latest.campaign != session.campaign
                    or character not in latest.characters
                    or latest.character_starts.get(character, 0) != joined_at
                    or latest.character_exits.get(character) != session.character_exits.get(character)
                    or latest.messages[:stop] != session.messages[:stop]
                ):
                    raise AppError("error.memories.scene_changed", status_code=409)
                current = read_archive(project, latest, character)
                if current.analyzed.get(session_id, 0) != checkpoint:
                    raise AppError("error.memories.scene_changed", status_code=409)
                known_ids = {entry.id for entry in current.entries}
                fresh = [entry for entry in batch.additions if entry.id not in known_ids]
                for entry in fresh:
                    plain_source(entry, latest, language)
                current.entries.extend(fresh)
                added.update(entry.id for entry in fresh)
                current.analyzed[session_id] = checkpoint = batch.end
                save_archive(project, latest, current, character)
            rejected += batch.rejected
        rejected += unify_memories(
            project, latest, npc, added, profile, provider_factory, character,
            player_name=player_name, language=language, unused_players=unused_players, collecting=collecting,
            voice=voice,
        )
        with ARCHIVE_LOCK:
            current = read_archive(project, latest, character)
        return MemoryAnalysisResult(**scene_view(current, latest).model_dump(), rejected_proposals=rejected)


def find_entry(archive: MemoryArchive, entry_id: str) -> MemoryEntry:
    entry = next((entry for entry in archive.entries if entry.id == entry_id), None)
    if entry is None:
        raise AppError("error.memories.not_found", status_code=404)
    return entry


def change_status(archive: MemoryArchive, entry: MemoryEntry, status: EntryStatus) -> None:
    """Move a memory to a new status; a merge archives its sources while approved and restores them otherwise."""
    if entry.status == "dismissed":
        raise AppError("error.proposal.dismissed", status_code=409)
    if status == "archived" and entry.status != "approved":
        raise AppError("error.memories.archive_only_approved", status_code=409)
    if status == "archived" and entry.pinned:
        raise AppError("error.memories.unpin_before_archive", status_code=409)
    if entry.status == "archived" and status != "approved":
        raise AppError("error.memories.archived_restore_only", status_code=409)
    sources = [source for source in archive.entries if source.id in entry.merged_from]
    if status == "approved" and entry.merged_from and entry.status == "pending":
        if len(sources) != len(entry.merged_from) or any(source.status != "approved" for source in sources):
            raise AppError("error.memories.merge_source_not_approved", status_code=409)
        # The pin moves with the text: to the merge on approval, back to its sources on undo.
        entry.pinned = any(source.pinned for source in sources)
        for source in sources:
            source.status, source.archive_reason, source.pinned = "archived", None, False
    if entry.status == "approved" and status in ("pending", "dismissed"):
        for source in sources:
            if source.status == "archived":
                source.status = "approved"
                source.pinned = entry.pinned
    entry.status = status
    entry.archive_reason = None
    if status != "approved":
        entry.pinned = False


def memories_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories")
    lock = ARCHIVE_LOCK

    def record_review(
        entry: MemoryEntry, character: Slug, decision: str, reason: DismissReason | None = None,
    ) -> None:
        """Write a tester's review of a proposal from the memory analysis, or of a merge, while collecting training data.

        A merge comes from Improve memories or Reorganize memories; the analysis proposals carry no task.
        """
        if entry.origin not in ("scene", "merge") or not read_settings().memory_data_collection:
            return
        task = {"task": "merge"} if entry.origin == "merge" else {}
        append_review(
            project, session=entry.session, character=character, entry_id=entry.id, by="tester", decision=decision, **task,
            reason=reason, model_text=entry.proposed_text or entry.text, text=entry.text, source=entry.source,
            intensity=entry.intensity, flagged_by=entry.flagged_by,
        )

    @router.get("")
    def get_memories(session_id: Slug, character: Slug | None = None) -> MemoryState:
        session = project.read(session_id)
        return read_memories(project, session, scene_character(session, character))

    @router.get("/markdown")
    def get_memory_markdown(session_id: Slug, character: Slug | None = None) -> MarkdownText:
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MarkdownText(markdown="")
        archive = read_archive(project, session, character)
        return MarkdownText(markdown=archive_markdown(project, session, archive, character))

    @router.post("/analyze")
    def analyze_memories(session_id: Slug, character: Slug | None = None) -> MemoryAnalysisResult:
        settings = read_settings()
        return analyze_scene_memories(
            project, session_id, settings.memory, provider_factory, language=settings.language, character=character,
            collecting=settings.memory_data_collection, voice=settings.memory_voice,
        )

    @router.put("/{entry_id}")
    def review_memory(
        session_id: Slug, entry_id: Slug, review: EntryReview, character: Slug | None = None,
    ) -> MemoryState:
        with lock:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            archive = read_archive(project, session, character)
            entry = find_entry(archive, entry_id)
            expected = review.expected
            if expected is not None and not entry.matches_content(expected):
                raise AppError("error.proposal.changed", status_code=409)
            if entry.status != review.status:
                if review.only_pending and entry.status != "pending":
                    raise AppError("error.memories.already_reviewed", status_code=409)
                change_status(archive, entry, review.status)
                save_archive(project, session, archive, character)
                record_review(entry, character, review.status, review.reason if review.status == "dismissed" else None)
            return scene_view(archive, session)

    @router.post("/manual")
    def add_memory(session_id: Slug, memory: ManualMemory, character: Slug | None = None) -> MemoryState:
        with lock:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            start = session.character_starts.get(character, 0)
            end = session.character_exits.get(character, len(session.messages))
            if not start <= memory.message < end or not session.messages[memory.message].narrated:
                raise AppError("error.memories.manual_message", status_code=422)
            passage = locate_quote(memory.quote, session.messages[memory.message].content)
            if passage is None:
                raise AppError("error.memories.manual_quote", status_code=422)
            archive = read_archive(project, session, character)
            entry = MemoryEntry(
                text=memory.text, source=memory.source, intensity=memory.intensity,
                evidence=[MemoryEvidence(message_number=memory.message + 1, quote=passage[:STORED_QUOTE_LENGTH])],
                id=memory_id(memory.text), session=session.id, message_numbers=[memory.message + 1],
                story_date=session.date_at(memory.message + 1), origin="manual", status="approved",
            )
            if any(existing.id == entry.id for existing in archive.entries):
                raise AppError("error.memories.manual_duplicate", status_code=409)
            archive.entries.append(entry)
            save_archive(project, session, archive, character)
            if read_settings().memory_data_collection:
                append_review(
                    project, session=session.id, character=character, entry_id=entry.id, by="tester",
                    decision="added", message_number=memory.message + 1, quote=entry.evidence[0].quote,
                    text=entry.text, source=entry.source, intensity=entry.intensity,
                )
            return scene_view(archive, session)

    @router.put("/{entry_id}/pin")
    def pin_memory(
        session_id: Slug, entry_id: Slug, request: PinRequest, character: Slug | None = None,
    ) -> MemoryState:
        with lock:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            archive = read_archive(project, session, character)
            entry = find_entry(archive, entry_id)
            if entry.status != "approved":
                raise AppError("error.memories.pin_only_approved", status_code=409)
            if entry.pinned != request.pinned:
                entry.pinned = request.pinned
                save_archive(project, session, archive, character)
            return scene_view(archive, session)

    @router.put("/{entry_id}/text")
    def edit_memory(session_id: Slug, entry_id: Slug, edit: MemoryEdit, character: Slug | None = None) -> MemoryState:
        with lock:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            archive = read_archive(project, session, character)
            entry = find_entry(archive, entry_id)
            if edit.only_pending and entry.status != "pending":
                raise AppError("error.proposal.not_pending", status_code=409)
            if entry.status == "dismissed":
                raise AppError("error.proposal.dismissed", status_code=409)
            if edit.expected is not None and not (entry.matches_content(edit.expected) or entry.matches_content(edit)):
                raise AppError("error.proposal.changed", status_code=409)
            changed = False
            if (entry.text, entry.source) != (edit.text, edit.source):
                entry.proposed_text = entry.proposed_text or entry.text
                entry.text, entry.source = edit.text, edit.source
                changed = True
            if edit.intensity is not None and edit.intensity != entry.intensity:
                entry.intensity = edit.intensity
                changed = True
            if changed:
                entry.edited_by_hand = True
                save_archive(project, session, archive, character)
                record_review(entry, character, "edited")
            return scene_view(archive, session)

    return router
