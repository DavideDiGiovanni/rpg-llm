from typing import Annotated, Any, Callable

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.models import Slug, scene_character
from app.core.storage import Project
from app.core.tasks import CLAIMS
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, MemoryVoice, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, joined_traits, read_archive, save_archive, scene_view
from app.memories.models import MemoryAnalysisResult, MemoryArchive, MemoryEntry, MemorySource, MemoryText, memory_id
from app.memories.prompts import memory_style


REORGANIZE_LIMIT = 40
# End scene reorganizes the memories on its own once the NPC has more approved, unpinned memories than this.
AUTOMATIC_THRESHOLD = 30


class ReorganizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # From End scene: reorganize only past the automatic threshold.
    automatic: bool = False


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
  un ricordo successivo cambia. Indica il motivo in una frase. I ricordi lievi sbiadiscono da soli con
  il tempo: non archiviarli solo perché sono poco importanti.
Ogni ricordo indica la sua intensità. Ogni ricordo compare al massimo in una proposta. Se i ricordi sono già in ordine, restituisci {"fusioni":[],"archiviazioni":[]}.
"""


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


def reorganize_messages(npc: str, candidates: list[MemoryEntry], style: str) -> list[ChatMessage]:
    sources = {
        "png": npc,
        "ricordi": [
            {"numero": number, "testo": entry.text, "fonte": entry.source, "intensita": entry.intensity}
            for number, entry in enumerate(candidates, start=1)
        ],
    }
    return json_request(f"{REORGANIZE_INSTRUCTIONS}{style}", sources)


def apply_proposals(
    analysis: ReorganizeAnalysis, candidates: list[MemoryEntry], archive: MemoryArchive, session_id: Slug,
    voice: MemoryVoice = "third",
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
        sources = [candidates[number - 1] for number in merge.numeri]
        entry = MemoryEntry(
            id=memory_id(merge.testo), text=merge.testo, source=merge.fonte, evidence=[], session=session_id,
            message_numbers=[], origin="merge", merged_from=[source.id for source in sources], voice=voice,
            **joined_traits(sources),
        )
        archive.entries.append(entry)
        by_id[entry.id] = entry
        outcomes.append({"kind": "merge", "numbers": merge.numeri, "outcome": "accepted", "id": entry.id})
    for proposal in analysis.archiviazioni:
        reason = unavailable([proposal.numero])
        if reason:
            outcomes.append({"kind": "archive", "numbers": [proposal.numero], "outcome": "rejected", "reason": reason})
            continue
        used.add(proposal.numero)
        archived = by_id[candidates[proposal.numero - 1].id]
        archived.status, archived.archive_reason = "archived", proposal.motivo
        outcomes.append({"kind": "archive", "numbers": [proposal.numero], "outcome": "accepted", "id": archived.id})
    return outcomes


def reorganize_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/reorganize")

    @router.post("/analyze")
    def propose_reorganization(
        session_id: Slug, request: ReorganizeRequest | None = None, character: Slug | None = None,
    ) -> MemoryAnalysisResult:
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MemoryAnalysisResult()
        key = ("reorganize", session.campaign, character)
        with CLAIMS.claim(key, session.campaign, "error.reorganize.running"):
            with ARCHIVE_LOCK:
                session = project.read(session_id)
                archive = read_archive(project, session, character)
            candidates = reorganize_candidates(archive)
            unpinned = sum(entry.status == "approved" and not entry.pinned for entry in archive.entries)
            if len(candidates) < 2 or (request and request.automatic and unpinned <= AUTOMATIC_THRESHOLD):
                return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
            npc = project.npc_name(session, character)
            settings = read_settings()
            messages = reorganize_messages(npc, candidates, memory_style(project, settings.language, settings.memory_voice))
            analysis, record = ask_structured(
                project, provider_factory, settings.memory, messages, REORGANIZE_SCHEMA,
                ReorganizeAnalysis, {"task": "reorganize", "session": session_id, "npc": npc, "character": character},
                collecting=settings.memory_data_collection,
            )
            with ARCHIVE_LOCK:
                latest = read_archive(project, session, character)
                outcomes = apply_proposals(analysis, candidates, latest, session_id, settings.memory_voice)
                record_analysis(project, {**record, "proposals": outcomes}, collecting=settings.memory_data_collection)
                if any(outcome["outcome"] == "accepted" for outcome in outcomes):
                    save_archive(project, session, latest, character)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            archived = sum(outcome["kind"] == "archive" and outcome["outcome"] == "accepted" for outcome in outcomes)
            return MemoryAnalysisResult(
                **scene_view(latest, session).model_dump(), rejected_proposals=rejected, archived=archived,
            )

    return router
