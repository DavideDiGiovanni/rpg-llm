import json
from datetime import UTC, datetime
from typing import Annotated, Any, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.memories import (
    ARCHIVE_LOCK,
    UNREADABLE_ANALYSIS,
    WRITING_RULES,
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryEntry,
    MemoryReview,
    MemorySource,
    MemoryState,
    MemoryText,
    append_memory_log,
    find_entry,
    memory_id,
    read_archive,
    save_archive,
    scene_view,
)
from app.provider import ChatMessage, ChatProvider, GameProfile, ProviderError, Settings, generate_structured_chat
from app.storage import Project, Slug

REORGANIZE_LIMIT = 40


class MergeProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numeri: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=2, max_length=3)]
    testo: MemoryText
    fonte: MemorySource


class ArchiveProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numero: Annotated[int, Field(strict=True, gt=0)]
    motivo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=200)]


class ReorganizeAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fusioni: Annotated[list[MergeProposal], Field(max_length=8)]
    archiviazioni: Annotated[list[ArchiveProposal], Field(max_length=10)]


REORGANIZE_SCHEMA = ReorganizeAnalysis.model_json_schema()
REORGANIZE_INSTRUCTIONS = """Riordina i ricordi del PNG indicato, così restano pochi e chiari in una campagna lunga.
Ricevi i ricordi approvati, numerati dal più vecchio al più recente, ciascuno con la fonte.
Proponi due tipi di modifiche:
- fusioni: da due a tre ricordi che descrivono lo stesso episodio o lo stesso fatto diventano un ricordo
  solo. Il testo fuso conserva tutti i fatti e i nomi dei ricordi d'origine e non aggiunge nulla. La fonte
  unisce le fonti d'origine, per esempio «vissuto in prima persona e detto da Berto».
- archiviazioni: un ricordo superato da uno più recente, per esempio una posizione o un accordo che
  un ricordo successivo cambia, oppure un ricordo di routine che non influenzerà incontri futuri. Indica
  il motivo in una frase.
Ogni ricordo compare al massimo in una proposta. Non archiviare aggressioni, violenze, minacce, ferite,
promesse, debiti o cambiamenti di fiducia che restano attuali. Se i ricordi sono già in ordine,
restituisci {"fusioni":[],"archiviazioni":[]}.
""" + WRITING_RULES


def reorganize_candidates(archive: MemoryArchive) -> list[MemoryEntry]:
    """The most recent approved memories the model may merge or archive, in chronological order."""
    merging = {
        source for entry in archive.entries if entry.status == "pending" for source in entry.merged_from
    }
    candidates = [
        entry for entry in archive.entries
        if entry.status == "approved" and not entry.pinned and entry.archive_reason is None and entry.id not in merging
    ]
    return candidates[-REORGANIZE_LIMIT:]


def reorganize_messages(npc: str, candidates: list[MemoryEntry]) -> list[ChatMessage]:
    sources = {
        "png": npc,
        "ricordi": [
            {"numero": number, "testo": entry.text, "fonte": entry.source}
            for number, entry in enumerate(candidates, start=1)
        ],
    }
    return [
        {"role": "system", "content": REORGANIZE_INSTRUCTIONS},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]


def apply_proposals(
    analysis: ReorganizeAnalysis, candidates: list[MemoryEntry], archive: MemoryArchive, session_id: Slug,
) -> list[dict[str, Any]]:
    """Add the valid proposals to the archive and return the outcome of each one."""
    by_id = {entry.id: entry for entry in archive.entries}
    used: set[int] = set()
    outcomes: list[dict[str, Any]] = []

    def unavailable(numbers: list[int]) -> str | None:
        if len(set(numbers)) != len(numbers) or any(number > len(candidates) for number in numbers):
            return "Numeri di ricordo non validi."
        if used & set(numbers):
            return "Ricordo già usato in un'altra proposta."
        if any(by_id[candidates[number - 1].id].status != "approved" for number in numbers):
            return "Ricordo non più approvato."
        return None

    for merge in analysis.fusioni:
        reason = unavailable(merge.numeri)
        if reason is None and memory_id(merge.testo) in by_id:
            reason = "Testo identico a un ricordo esistente."
        if reason:
            outcomes.append({"kind": "merge", "numbers": merge.numeri, "outcome": "rejected", "reason": reason})
            continue
        used.update(merge.numeri)
        entry = MemoryEntry(
            id=memory_id(merge.testo), text=merge.testo, source=merge.fonte, evidence=[], session=session_id,
            message_numbers=[], origin="merge", merged_from=[candidates[number - 1].id for number in merge.numeri],
        )
        archive.entries.append(entry)
        by_id[entry.id] = entry
        outcomes.append({"kind": "merge", "numbers": merge.numeri, "outcome": "accepted"})
    for proposal in analysis.archiviazioni:
        reason = unavailable([proposal.numero])
        if reason:
            outcomes.append({"kind": "archive", "numbers": [proposal.numero], "outcome": "rejected", "reason": reason})
            continue
        used.add(proposal.numero)
        by_id[candidates[proposal.numero - 1].id].archive_reason = proposal.motivo
        outcomes.append({"kind": "archive", "numbers": [proposal.numero], "outcome": "accepted"})
    return outcomes


def reorganize_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/reorganize")
    running: set[tuple[str, str]] = set()

    @router.post("/analyze")
    def propose_reorganization(session_id: Slug) -> MemoryAnalysisResult:
        session = project.read(session_id)
        key = (session.campaign, session.character)
        with ARCHIVE_LOCK:
            if key in running:
                raise HTTPException(status_code=409, detail="Un riordino dei ricordi è già in corso per questo PNG.")
            archive = read_archive(project, session)
            running.add(key)
        try:
            candidates = reorganize_candidates(archive)
            if len(candidates) < 2:
                return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
            npc = project.npc_name(session)
            profile = read_settings().memory
            result = generate_structured_chat(
                provider_factory(profile), reorganize_messages(npc, candidates), REORGANIZE_SCHEMA,
            )
            record: dict[str, Any] = {
                "time": datetime.now(UTC).isoformat(timespec="seconds"), "task": "reorganize", "session": session_id,
                "npc": npc, "model": profile.model, "done_reason": result.done_reason, "response": result.content,
            }
            if result.done_reason == "length":
                append_memory_log(project, record)
                raise ProviderError("La risposta di Memoria è stata troncata. Aumenta il limite di generazione.")
            try:
                analysis = ReorganizeAnalysis.model_validate_json(result.content)
            except ValidationError as error:
                append_memory_log(project, record)
                raise ProviderError(UNREADABLE_ANALYSIS) from error
            with ARCHIVE_LOCK:
                latest = read_archive(project, session)
                outcomes = apply_proposals(analysis, candidates, latest, session_id)
                append_memory_log(project, {**record, "proposals": outcomes})
                if any(outcome["outcome"] == "accepted" for outcome in outcomes):
                    save_archive(project, session, latest)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)
        finally:
            with ARCHIVE_LOCK:
                running.discard(key)

    @router.put("/{entry_id}")
    def review_archiving(session_id: Slug, entry_id: Slug, review: MemoryReview) -> MemoryState:
        if review.status == "pending":
            raise HTTPException(status_code=422, detail="Un'archiviazione si approva o si scarta.")
        session = project.read(session_id)
        with ARCHIVE_LOCK:
            archive = read_archive(project, session)
            entry = find_entry(archive, entry_id)
            if entry.archive_reason is None:
                raise HTTPException(status_code=404, detail="Archiviazione non trovata.")
            if review.status == "approved":
                entry.status = "archived"
            entry.archive_reason = None
            save_archive(project, session, archive)
            return scene_view(archive, session)

    return router
