import json
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from threading import RLock
from typing import Annotated, Any, Callable, Literal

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
)

from app.core.models import ProjectDataError, Session, SessionSummary, Slug
from app.core.schemas import MarkdownText, ProposalReview
from app.core.storage import Project, write_atomically
from app.core.story_time import StoryDate
from app.core.tasks import CLAIMS
from app.i18n import WRITTEN_IN, AppError, Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.repetitions import Repetition, ask_repetitions, check_repetitions
from app.llm.structured import ask_structured, json_request
from app.llm.tokens import estimate_tokens, fill_budget
from app.scenes.context import cut_points
from app.scenes.focus import scene_focus
from app.scenes.transcript import STORED_QUOTE_LENGTH, find_quote, narrator_message_numbers, transcript_items
from app.training.collection import append_review
from app.world.aliases import name_key


KnownBy = Literal["pubblico", "presenti", "segreto"]
WORLD_STATE_FILE = "world_state.json"
# The world state as Markdown, regenerated from WORLD_STATE_FILE.
WORLD_STATE_PAGE = "world_state.md"
FactKind = Literal["personaggio", "luogo"]
Status = Literal["pending", "approved", "dismissed"]
KNOWN_BY_LABELS = {"pubblico": "noto a tutti", "presenti": "noto solo ai presenti", "segreto": "segreto"}
SECTIONS = {"personaggio": "Personaggi", "luogo": "Luoghi"}
BATCH_TOKENS = 4_000
CARRY_MESSAGES = 4
RECENT_EVENTS = 10
WORLD_EVENT_LENGTH = 500
WORLD_FACT_LENGTH = 800
# Guards every read-modify-write of a world archive.
WORLD_LOCK = RLock()
GENERATED_NOTICE = "<!-- Generato dall'app dallo stato del mondo approvato. -->"


class WorldEvidence(BaseModel):
    session: Slug
    message_number: Annotated[int, Field(gt=0)]
    quote: Annotated[str, StringConstraints(max_length=STORED_QUOTE_LENGTH)]


class WorldEvent(BaseModel):
    id: Slug
    text: str
    proposed_text: str | None = None
    known_by: KnownBy
    # Off-screen events happened between scenes: they have no transcript evidence.
    evidence: WorldEvidence | None
    origin: Literal["scene", "offscreen"] = "scene"
    status: Status = "pending"
    # The ordinal day is kept for older archives and clients.
    day: PositiveInt | None = None
    story_date: StoryDate | None = None

    def date_label(self) -> str:
        date = self.story_date or (StoryDate(day=self.day) if self.day else None)
        return date.label(include_moment=False) if date else ""


class WorldFact(BaseModel):
    """One version of what is true now about a character or a place."""

    id: Slug
    kind: FactKind
    subject: str
    text: str
    proposed_text: str | None = None
    evidence: WorldEvidence | None = None
    origin: Literal["model", "manual", "offscreen"]
    status: Status = "pending"
    created_at: AwareDatetime


class WorldArchive(BaseModel):
    """The world state of a campaign. Fact versions keep their approval order: the last approved one is in force."""

    analyzed: dict[Slug, NonNegativeInt] = Field(default_factory=dict)
    events: list[WorldEvent] = Field(default_factory=list)
    facts: list[WorldFact] = Field(default_factory=list)


class WorldState(BaseModel):
    """The campaign world state as seen from one scene."""

    analyzed_messages: NonNegativeInt = 0
    events: list[WorldEvent] = Field(default_factory=list)
    facts: list[WorldFact] = Field(default_factory=list)
    rejected_proposals: NonNegativeInt = 0


EventText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=WORLD_EVENT_LENGTH)]
FactText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=WORLD_FACT_LENGTH)]


class WorldReview(ProposalReview):
    expected_text: str | None = None


class WorldEventEdit(BaseModel):
    text: EventText
    expected_text: str | None = None


class WorldFactEdit(BaseModel):
    text: FactText
    expected_text: str | None = None


class ManualFact(BaseModel):
    kind: FactKind
    subject: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    text: FactText


Quote = Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=STORED_QUOTE_LENGTH)]
MessageNumber = Annotated[int, Field(strict=True, gt=0)]


class EventProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The quote comes first: structured output follows this order, so the text is written from the quote.
    message_number: MessageNumber
    citazione: Quote
    testo: EventText
    noto_a: KnownBy


class FactProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    message_number: MessageNumber
    citazione: Quote
    testo: FactText


class WorldAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eventi: Annotated[list[EventProposal], Field(max_length=5)]
    personaggi: Annotated[list[FactProposal], Field(max_length=4)]
    luoghi: Annotated[list[FactProposal], Field(max_length=3)]


class EventUnification(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ripetizioni: Annotated[list[Repetition], Field(max_length=10)]


WORLD_SCHEMA = WorldAnalysis.model_json_schema()
UNIFY_SCHEMA = EventUnification.model_json_schema()
UNIFY_INSTRUCTIONS = """Uniforma gli eventi dello stato del mondo di una campagna, così lo stesso fatto non compare due volte.
Ricevi gli eventi numerati in ordine: prima quelli già presenti, poi i nuovi, a partire dal numero
primo_nuovo. Per ogni nuovo evento che racconta lo stesso fatto di un evento con un numero più basso,
anche con parole o dettagli diversi, indica in nuovo il suo numero e in precedente il numero
dell'evento che ripete. Eventi diversi restano separati, anche quando riguardano le stesse persone.
Ogni evento compare al massimo in un'indicazione. Se nessun nuovo evento ripete un evento precedente,
restituisci {"ripetizioni":[]}."""
WORLD_INSTRUCTIONS = """Aggiorna lo stato del mondo di una campagna di gioco di ruolo a partire dai nuovi turni di una scena.
Lo stato del mondo registra ciò che è davvero accaduto, anche quando nessun personaggio lo sa.
- eventi: fatti nuovi e durevoli che contano per il seguito della campagna, come violenze, accordi,
  scoperte, ferite, morti, spostamenti importanti e cambiamenti di potere. Ometti saluti, convenevoli,
  dettagli di routine, rumori isolati e altri indizi il cui significato resta da chiarire.
  In noto_a indica chi ne è a conoscenza: pubblico se lo sa o lo saprà la
  comunità, presenti se lo sanno solo i testimoni, segreto se chi lo sa lo tiene nascosto.
- personaggi: per ogni personaggio la cui posizione o condizione è cambiata, dove si trova ora e in
  che condizioni: ferite, stato d'animo duraturo, oggetti importanti. In nome usa il nome del
  personaggio; per il personaggio del giocatore usa il nome in personaggio_del_giocatore.
- luoghi: cambiamenti durevoli di un luogo, come danni, nuove regole o chi lo controlla. luogo_della_scena
  indica il luogo della scena dal più interno al più esterno; in nome usa il nome di un solo luogo.
Ogni voce di personaggi e luoghi riscrive per intero la situazione in vigore: conserva ciò che resta vero.
In testo usa al massimo 500 caratteri per un evento e 800 per la situazione di un personaggio o luogo.
Scrivi in terza persona. Il narratore si rivolge al giocatore in seconda persona; le
parole giocatore, narratore, user e assistant indicano chi scrive un messaggio e non sono nomi.
Per ogni voce copia in citazione un frammento letterale di al massimo 500 caratteri di un messaggio del narratore che la
prova e indica il suo message_number, scelto da numeri_validi.
Usa lo stato in vigore e gli eventi recenti per evitare duplicati. Se nulla cambia, restituisci liste vuote."""


def campaign_dir(project: Project, session: SessionSummary) -> Path:
    path = project.campaign_dir(session.world, session.campaign).resolve()
    if not path.is_relative_to(project.root):
        raise ProjectDataError("error.world.outside_project")
    return path


def read_campaign_world(project: Project, world: Slug, campaign: Slug) -> WorldArchive:
    """The world state of a campaign, empty before the first analysis."""
    path = project.campaign_dir(world, campaign) / WORLD_STATE_FILE
    try:
        return WorldArchive.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return WorldArchive()
    except (ValidationError, UnicodeError) as error:
        raise ProjectDataError("error.world.unreadable") from error


def read_world(project: Project, session: Session) -> WorldArchive:
    archive = read_campaign_world(project, session.world, session.campaign)
    if archive.analyzed.get(session.id, 0) > len(session.messages):
        raise ProjectDataError("error.world.ahead_of_scene")
    return archive


def facts_in_force(archive: WorldArchive) -> list[WorldFact]:
    """The version in force for each character and place, characters first, by name."""
    in_force: dict[tuple[str, str], WorldFact] = {}
    for fact in archive.facts:
        if fact.status == "approved":
            in_force[fact.kind, fact.subject.casefold()] = fact
    return sorted(in_force.values(), key=lambda fact: (fact.kind != "personaggio", fact.subject.casefold()))


def world_markdown(facts: list[WorldFact], events: list[WorldEvent]) -> str:
    lines = [
        "# Stato del mondo",
        "",
        "Ciò che è davvero accaduto in questa campagna. I PNG conoscono soltanto ciò che hanno visto, "
        "sentito o appreso: un fatto segreto o noto solo ai presenti resta ignoto agli altri.",
    ]
    for kind, title in SECTIONS.items():
        section = [fact for fact in facts if fact.kind == kind]
        if section:
            lines += ["", f"## {title}"]
            for fact in section:
                lines += ["", f"### {fact.subject}", "", fact.text]
    lines += ["", "## Eventi", ""]
    for event in events:
        label = event.date_label()
        when = f"{label}: " if label else ""
        lines.append(f"- {when}{event.text} ({KNOWN_BY_LABELS[event.known_by]})")
    if not events:
        lines.append("Nessun evento approvato.")
    return "\n".join(lines)


def save_world(project: Project, session: SessionSummary, archive: WorldArchive) -> None:
    """Save the archive and regenerate world_state.md from what is approved."""
    folder = campaign_dir(project, session)
    write_atomically(project.root, folder / WORLD_STATE_FILE, (archive.model_dump_json(indent=2) + "\n").encode("utf-8"))
    markdown = f"{GENERATED_NOTICE}\n\n{archive_markdown(archive)}\n"
    write_atomically(project.root, folder / WORLD_STATE_PAGE, markdown.encode("utf-8"))


def archive_markdown(archive: WorldArchive) -> str:
    """The text of world_state.md: the facts in force and every approved event."""
    return world_markdown(facts_in_force(archive), [event for event in archive.events if event.status == "approved"])


def world_view(archive: WorldArchive, session: SessionSummary, rejected: int = 0) -> WorldState:
    return WorldState(
        analyzed_messages=archive.analyzed.get(session.id, 0), events=archive.events, facts=archive.facts,
        rejected_proposals=rejected,
    )


def world_context(project: Project, session: Session, budget: int) -> str:
    """The world state as in world_state.md, filling the budget in order of priority.

    First the facts about the location, the cast, the player character and the people in the scene,
    then those about the locations containing the scene's location, then the approved events, recent first,
    then the other facts. The text keeps the order of world_state.md.
    """
    archive = read_world(project, session)
    facts = facts_in_force(archive)
    events = [event for event in archive.events if event.status == "approved"]
    location, *containing = project.scene_location_names(session)
    focus = scene_focus(project, session, location)
    scene_subjects = {name_key(location), *(name_key(project.npc_name(session, npc)) for npc in session.characters)}
    containing_subjects = {name_key(name) for name in containing}

    def rank(item: WorldFact | WorldEvent) -> int:
        if isinstance(item, WorldEvent):
            return 3
        if name_key(item.subject) in scene_subjects:
            return 0
        if focus.mentions(item.subject):
            return 1
        return 2 if name_key(item.subject) in containing_subjects else 4

    def render(items: list[WorldFact | WorldEvent]) -> str:
        ids = {item.id for item in items}
        return world_markdown([fact for fact in facts if fact.id in ids], [event for event in events if event.id in ids])

    chosen = fill_budget(sorted([*facts, *reversed(events)], key=rank), render, budget)
    return render(chosen) if chosen else ""


def batch_bounds(session: Session, start: int, stop: int) -> list[tuple[int, int]]:
    """Split the unanalyzed turns at turn boundaries into batches of about BATCH_TOKENS each."""
    bounds: list[tuple[int, int]] = []
    batch_start = previous = start
    for end in [*cut_points(session.messages, start, stop), stop]:
        if end <= batch_start:
            continue
        size = estimate_tokens([{"role": "user", "content": m.content} for m in session.messages[batch_start:end]])
        if size > BATCH_TOKENS and previous > batch_start:
            bounds.append((batch_start, previous))
            batch_start = previous
        previous = end
    if previous > batch_start:
        bounds.append((batch_start, previous))
    return bounds


def world_messages(
    project: Project, session: Session, archive: WorldArchive, start: int, end: int, *, language: Language,
) -> list[ChatMessage]:
    facts = facts_in_force(archive)
    carry = max(0, start - CARRY_MESSAGES)
    sources = {
        "personaggio_del_giocatore": project.player_name(session),
        "luogo_della_scena": " › ".join(project.scene_location_names(session)),
        "stato_in_vigore": {
            title.casefold(): {fact.subject: fact.text for fact in facts if fact.kind == kind}
            for kind, title in SECTIONS.items()
        },
        "eventi_recenti": [event.text for event in archive.events if event.status != "dismissed"][-RECENT_EVENTS:],
        "numeri_validi": narrator_message_numbers(session, start, end),
        "raccordo": transcript_items(session, carry, start, authors=project.scene_authors(session)),
        "nuovi_messaggi": transcript_items(session, start, end, authors=project.scene_authors(session)),
    }
    return json_request(f"{WORLD_INSTRUCTIONS}\n{WRITTEN_IN[language]}", sources)


def world_schema(session: Session, start: int, end: int) -> dict:
    """The analysis schema, with the quoted message numbers limited to the narrator messages of the batch."""
    schema = deepcopy(WORLD_SCHEMA)
    numbers = narrator_message_numbers(session, start, end)
    for proposal in ("EventProposal", "FactProposal"):
        schema["$defs"][proposal]["properties"]["message_number"]["enum"] = numbers
    return schema


def evidence_for(session: Session, start: int, end: int, number: int, quote: str) -> WorldEvidence:
    index = number - 1
    if not start <= index < end or not session.messages[index].narrated:
        raise ValueError("La citazione non viene da un nuovo messaggio del narratore.")
    found = find_quote(session, number, quote, start, end)
    if found is None:
        raise ValueError("La citazione non coincide con la trascrizione.")
    index, passage = found
    return WorldEvidence(session=session.id, message_number=index + 1, quote=passage[:STORED_QUOTE_LENGTH])


def supersede_pending(facts: list[WorldFact], kind: str, subject: str) -> None:
    """Keep proposals corrected by the player available for review when a new fact arrives."""
    for older in facts:
        if older.proposed_text is None and (older.status, older.kind, older.subject.casefold()) == (
            "pending", kind, subject.casefold()
        ):
            older.status = "dismissed"


def identifier(*parts: str) -> str:
    return sha256(json.dumps([" ".join(part.casefold().split()) for part in parts]).encode("utf-8")).hexdigest()


def world_updates(
    analysis: WorldAnalysis, session: Session, archive: WorldArchive, start: int, end: int,
) -> tuple[list[WorldEvent], list[WorldFact], list[dict[str, Any]]]:
    """Turn the model's proposals into pending events and facts, and describe the outcome of each."""
    known = {item.id for item in [*archive.events, *archive.facts]}
    in_force = {(fact.kind, fact.subject.casefold()): " ".join(fact.text.split()) for fact in facts_in_force(archive)}
    now = datetime.now(UTC)
    events: list[WorldEvent] = []
    facts: list[WorldFact] = []
    outcomes: list[dict[str, Any]] = []

    def outcome(kind: str, subject: str, reason: str | None, item_id: str | None = None) -> None:
        result = {"kind": kind, "subject": subject, "outcome": "rejected" if reason else "accepted"}
        if item_id:
            result["id"] = item_id
        outcomes.append({**result, "reason": reason} if reason else result)

    for proposal in analysis.eventi:
        try:
            evidence = evidence_for(session, start, end, proposal.message_number, proposal.citazione)
        except ValueError as error:
            outcome("evento", proposal.testo, str(error))
            continue
        event_id = identifier("evento", proposal.testo)
        if event_id in known:
            outcome("evento", proposal.testo, "L'evento è già nell'archivio.")
            continue
        date = session.date_at(evidence.message_number)
        events.append(WorldEvent(
            id=event_id, text=proposal.testo, known_by=proposal.noto_a, evidence=evidence,
            day=date.ordinal if date else None, story_date=date,
        ))
        known.add(event_id)
        outcome("evento", proposal.testo, None, event_id)

    for kind, proposals in (("personaggio", analysis.personaggi), ("luogo", analysis.luoghi)):
        for proposal in proposals:
            try:
                evidence = evidence_for(session, start, end, proposal.message_number, proposal.citazione)
            except ValueError as error:
                outcome(kind, proposal.nome, str(error))
                continue
            fact_id = identifier(kind, proposal.nome, proposal.testo)
            if in_force.get((kind, proposal.nome.casefold())) == " ".join(proposal.testo.split()):
                outcome(kind, proposal.nome, "Il testo coincide con quello in vigore.")
            elif fact_id in known:
                outcome(kind, proposal.nome, "La proposta è già nell'archivio.")
            else:
                supersede_pending([*archive.facts, *facts], kind, proposal.nome)
                facts.append(WorldFact(
                    id=fact_id, kind=kind, subject=proposal.nome, text=proposal.testo, evidence=evidence,
                    origin="model", created_at=now,
                ))
                known.add(fact_id)
                outcome(kind, proposal.nome, None, fact_id)
    return events, facts, outcomes


def unify_events(
    project: Project, session: Session, new_ids: set[str], profile: GameProfile,
    provider_factory: Callable[[GameProfile], ChatProvider], *, collecting: bool = False,
) -> int:
    """Discard the new events that repeat an earlier event, and return how many were discarded.

    When the model fails, the events stay as the analysis produced them.
    """
    with WORLD_LOCK:
        archive = read_world(project, session)
    unification = ask_repetitions(
        project, provider_factory, profile, archive.events, new_ids, UNIFY_INSTRUCTIONS, {},
        UNIFY_SCHEMA, EventUnification, {"task": "world-unify", "session": session.id}, collecting=collecting,
    )
    if unification is None:
        return 0
    items = unification.items
    outcomes: list[dict[str, Any]] = []
    with WORLD_LOCK:
        latest = read_world(project, session)
        by_id = {event.id: event for event in latest.events}
        reasons = check_repetitions(unification.reply.ripetizioni, len(items), unification.first_new)
        for repetition, reason in zip(unification.reply.ripetizioni, reasons):
            numbers = [repetition.nuovo, repetition.precedente]
            if reason is None:
                new, previous = (items[number - 1] for number in numbers)
                event, earlier = by_id.get(new.id), by_id.get(previous.id)
                if event is not None and event.proposed_text is None and earlier is not None and (
                    event.status, event.text, earlier.text
                ) == ("pending", new.text, previous.text):
                    event.status = "dismissed"
                    outcomes.append({"numbers": numbers, "kind": "duplicato", "outcome": "accepted", "id": event.id})
                    continue
                reason = "L'evento è cambiato nel frattempo."
            outcomes.append({"numbers": numbers, "outcome": "rejected", "reason": reason})
        if any(outcome["outcome"] == "accepted" for outcome in outcomes):
            save_world(project, session, latest)
    record_analysis(project, {**unification.record, "proposals": outcomes}, collecting=collecting)
    duplicates = [outcome["id"] for outcome in outcomes if outcome["outcome"] == "accepted"]
    if collecting:
        record_app_dismissals(project, session, duplicates, "duplicate")
    return len(duplicates)


def record_app_dismissals(project: Project, session: Session, item_ids: list[str], reason: str) -> None:
    """Write the world proposals the app dismissed as review events, so their analysis is settled."""
    for item_id in item_ids:
        append_review(
            project, session=session.id, character=None, entry_id=item_id, by="app", decision="dismissed",
            reason=reason, task="world",
        )


def analyze_scene_world(
    project: Project, session_id: Slug, profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider],
    *, language: Language, message_limit: int | None = None, collecting: bool = False,
) -> WorldState:
    """Analyze the scene turns not yet reviewed for world changes, saving after each batch."""
    session = project.read(session_id)
    with CLAIMS.claim(("world-analysis", session_id), session.campaign, "error.world.update_running"):
        with WORLD_LOCK:
            archive = read_world(project, session)
        messages = session.messages[:message_limit]
        stop = max((index + 1 for index, message in enumerate(messages) if message.role == "assistant"), default=0)
        checkpoint = archive.analyzed.get(session_id, 0)
        if stop <= checkpoint:
            return world_view(archive, session)
        rejected = 0
        added: set[str] = set()
        for start, end in batch_bounds(session, checkpoint, stop):
            analysis, record = WorldAnalysis(eventi=[], personaggi=[], luoghi=[]), None
            if narrator_message_numbers(session, start, end):
                messages = world_messages(project, session, archive, start, end, language=language)
                analysis, record = ask_structured(
                    project, provider_factory, profile, messages, world_schema(session, start, end), WorldAnalysis,
                    {"task": "world", "session": session_id, "messages": [start + 1, end]}, collecting=collecting,
                )
            with WORLD_LOCK:
                latest = project.read(session_id)
                archive = read_world(project, latest)
                if latest.messages[:stop] != session.messages[:stop] or archive.analyzed.get(session_id, 0) != start:
                    raise AppError("error.world.scene_changed", status_code=409)
                pending = {fact.id for fact in archive.facts if fact.status == "pending"}
                events, facts, outcomes = world_updates(analysis, session, archive, start, end)
                if record is not None:
                    record_analysis(project, {**record, "proposals": outcomes}, collecting=collecting)
                if collecting:
                    superseded = [fact.id for fact in archive.facts if fact.id in pending and fact.status == "dismissed"]
                    record_app_dismissals(project, session, superseded, "superseded")
                archive.events.extend(events)
                archive.facts.extend(facts)
                archive.analyzed[session_id] = end
                save_world(project, session, archive)
            added.update(event.id for event in events)
            rejected += sum(item["outcome"] == "rejected" for item in outcomes)
        rejected += unify_events(project, session, added, profile, provider_factory, collecting=collecting)
        with WORLD_LOCK:
            archive = read_world(project, session)
        return world_view(archive, session, rejected)


def world_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/world")

    @router.get("")
    def get_world(session_id: Slug) -> WorldState:
        session = project.read(session_id)
        return world_view(read_world(project, session), session)

    @router.get("/markdown")
    def get_world_markdown(session_id: Slug) -> MarkdownText:
        return MarkdownText(markdown=archive_markdown(read_world(project, project.read(session_id))))

    @router.post("/analyze")
    def analyze_world(session_id: Slug) -> WorldState:
        settings = read_settings()
        return analyze_scene_world(
            project, session_id, settings.memory, provider_factory, language=settings.language,
            collecting=settings.memory_data_collection,
        )

    def find_item[T: (WorldEvent, WorldFact)](collection: list[T], item_id: Slug) -> T:
        item = next((candidate for candidate in collection if candidate.id == item_id), None)
        if item is None:
            raise AppError("error.world.entry_not_found", status_code=404)
        return item

    def review[T: (WorldEvent, WorldFact)](
        session_id: Slug, items: Callable[[WorldArchive], list[T]], item_id: Slug, decision: ProposalReview,
    ) -> WorldState:
        with WORLD_LOCK:
            session = project.read(session_id)
            archive = read_world(project, session)
            collection = items(archive)
            item = find_item(collection, item_id)
            status = decision.status
            expected_text = decision.expected_text if isinstance(decision, WorldReview) else None
            if expected_text is not None and item.text != expected_text:
                raise AppError("error.proposal.changed", status_code=409)
            if item.status == "dismissed" and status != "dismissed":
                raise AppError("error.proposal.dismissed", status_code=409)
            if item.status != status:
                item.status = status
                # The last approved version of a fact is in force; events keep their chronological order.
                if status == "approved" and isinstance(item, WorldFact):
                    collection.remove(item)
                    collection.append(item)
                save_world(project, session, archive)
                if item.origin != "offscreen" and read_settings().memory_data_collection:
                    append_review(
                        project, session=session.id, character=None, entry_id=item.id, by="tester",
                        decision=status, task="world", model_text=item.proposed_text or item.text, text=item.text,
                    )
            return world_view(archive, session)

    def edit_proposal[T: (WorldEvent, WorldFact)](
        session_id: Slug, items: Callable[[WorldArchive], list[T]], item_id: Slug, edit: WorldEventEdit | WorldFactEdit,
    ) -> WorldState:
        with WORLD_LOCK:
            session = project.read(session_id)
            archive = read_world(project, session)
            item = find_item(items(archive), item_id)
            if item.status != "pending":
                raise AppError("error.proposal.not_pending", status_code=409)
            if item.text != edit.text:
                if edit.expected_text is not None and item.text != edit.expected_text:
                    raise AppError("error.proposal.changed", status_code=409)
                if item.proposed_text is None:
                    item.proposed_text = item.text
                item.text = edit.text
                save_world(project, session, archive)
            return world_view(archive, session)

    @router.put("/events/{event_id}")
    def review_event(session_id: Slug, event_id: Slug, decision: WorldReview) -> WorldState:
        return review(session_id, lambda archive: archive.events, event_id, decision)

    @router.put("/facts/{fact_id}")
    def review_fact(session_id: Slug, fact_id: Slug, decision: WorldReview) -> WorldState:
        return review(session_id, lambda archive: archive.facts, fact_id, decision)

    @router.patch("/events/{event_id}")
    def edit_event_proposal(session_id: Slug, event_id: Slug, edit: WorldEventEdit) -> WorldState:
        return edit_proposal(session_id, lambda archive: archive.events, event_id, edit)

    @router.patch("/facts/{fact_id}")
    def edit_fact_proposal(session_id: Slug, fact_id: Slug, edit: WorldFactEdit) -> WorldState:
        return edit_proposal(session_id, lambda archive: archive.facts, fact_id, edit)

    @router.post("/facts/manual")
    def edit_fact(session_id: Slug, edit: ManualFact) -> WorldState:
        with WORLD_LOCK:
            session = project.read(session_id)
            archive = read_world(project, session)
            now = datetime.now(UTC)
            archive.facts.append(WorldFact(
                id=identifier(edit.kind, edit.subject, edit.text, now.isoformat()), kind=edit.kind,
                subject=edit.subject, text=edit.text, origin="manual", status="approved", created_at=now,
            ))
            save_world(project, session, archive)
            return world_view(archive, session)

    return router
