import json
from typing import Annotated, Callable

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.i18n import AppError
from app.memories import (
    ARCHIVE_LOCK,
    WRITING_RULES,
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryEdit,
    MemoryEntry,
    MemoryReview,
    MemorySource,
    MemoryState,
    MemoryText,
    append_memory_log,
    ask_structured,
    read_archive,
    save_archive,
    scene_view,
)
from app.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.storage import Project, ProjectDataError, Session, Slug
from app.tasks import CLAIMS

REWRITE_LIMIT = 12
CONTEXT_CHARACTERS = 500


class RewriteProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    numero: Annotated[int, Field(strict=True, gt=0)]
    testo: MemoryText
    fonte: MemorySource


class RewriteAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    riscritture: Annotated[list[RewriteProposal], Field(max_length=REWRITE_LIMIT)]


REWRITE_SCHEMA = RewriteAnalysis.model_json_schema()
REWRITE_INSTRUCTIONS = """Riscrivi i ricordi del PNG indicato perché siano chiari dal suo punto di vista.
Ricevi i ricordi approvati, numerati, ciascuno con la fonte, il frammento del narratore che lo prova
e il messaggio del giocatore che lo precede. Usali per capire chi ha parlato o agito e con quale
nome il PNG conosce le persone.
Correggi soltanto la forma: non aggiungere né togliere fatti. Correggi anche la fonte quando non
segue le regole, per esempio quando contiene numeri di messaggio, frasi copiate dalla trascrizione
o il nome del PNG stesso. Restituisci soltanto i ricordi con testo o fonte da correggere, con il loro
numero, e ometti quelli già corretti. Se sono tutti corretti, restituisci {"riscritture":[]}.
""" + WRITING_RULES


def player_context(scenes: dict[str, Session | None], project: Project, entry: MemoryEntry) -> str:
    """The player's message before the cited narrator message, which often says who spoke."""
    if entry.session not in scenes:
        try:
            scenes[entry.session] = project.read(entry.session)
        except (OSError, ProjectDataError):
            scenes[entry.session] = None
    scene = scenes[entry.session]
    index = entry.evidence[0].message_number - 2
    if scene is None or not 0 <= index < len(scene.messages) or scene.messages[index].role != "user":
        return ""
    return scene.messages[index].content[:CONTEXT_CHARACTERS]


def rewrite_messages(
    project: Project, npc: str, archive: MemoryArchive,
) -> tuple[list[ChatMessage], list[MemoryEntry]]:
    """Build the request and return the memories in the order the model sees them, numbered from 1."""
    candidates = [
        entry for entry in archive.entries if entry.status == "approved" and entry.rewrite is None and entry.evidence
    ]
    candidates = candidates[-REWRITE_LIMIT:]
    scenes: dict[str, Session | None] = {}
    sources = {
        "png": npc,
        "ricordi": [
            {"numero": number, "testo": entry.text, "fonte": entry.source,
             "citazione": entry.evidence[0].quote, "messaggio_del_giocatore": player_context(scenes, project, entry)}
            for number, entry in enumerate(candidates, start=1)
        ],
    }
    messages: list[ChatMessage] = [
        {"role": "system", "content": REWRITE_INSTRUCTIONS},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]
    return messages, candidates


def rewrites_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/rewrites")

    @router.post("/analyze")
    def propose_rewrites(session_id: Slug) -> MemoryAnalysisResult:
        session = project.read(session_id)
        key = ("rewrites", session.campaign, session.character)
        with CLAIMS.claim(key, session.campaign, "error.rewrites.running"):
            with ARCHIVE_LOCK:
                archive = read_archive(project, session)
            npc = project.npc_name(session)
            profile = read_settings().memory
            messages, candidates = rewrite_messages(project, npc, archive)
            if not candidates:
                return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
            analysis, record = ask_structured(
                project, provider_factory(profile), profile, messages, REWRITE_SCHEMA, RewriteAnalysis,
                {"task": "rewrite", "session": session_id, "npc": npc},
            )
            proposals = {proposal.numero: proposal for proposal in analysis.riscritture}
            outcomes = []
            with ARCHIVE_LOCK:
                latest = read_archive(project, session)
                by_id = {entry.id: entry for entry in latest.entries}
                for number, proposal in proposals.items():
                    entry = by_id.get(candidates[number - 1].id) if number <= len(candidates) else None
                    if entry is None or entry.status != "approved":
                        outcomes.append({"number": number, "outcome": "rejected", "reason": "Ricordo non disponibile."})
                    elif (entry.text, entry.source) == (proposal.testo, proposal.fonte):
                        outcomes.append({"number": number, "outcome": "rejected", "reason": "Testo invariato."})
                    else:
                        entry.rewrite = MemoryEdit(text=proposal.testo, source=proposal.fonte)
                        outcomes.append({"number": number, "outcome": "accepted"})
                append_memory_log(project, {**record, "proposals": outcomes})
                if any(outcome["outcome"] == "accepted" for outcome in outcomes):
                    save_archive(project, session, latest)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)

    @router.put("/{entry_id}")
    def review_rewrite(session_id: Slug, entry_id: Slug, review: MemoryReview) -> MemoryState:
        if review.status == "pending":
            raise AppError("error.rewrites.pending_review", status_code=422)
        session = project.read(session_id)
        with ARCHIVE_LOCK:
            archive = read_archive(project, session)
            entry = next((entry for entry in archive.entries if entry.id == entry_id), None)
            if entry is None or entry.rewrite is None:
                raise AppError("error.rewrites.not_found", status_code=404)
            if review.status == "approved":
                entry.proposed_text = entry.proposed_text or entry.text
                entry.text, entry.source = entry.rewrite.text, entry.rewrite.source
            entry.rewrite = None
            save_archive(project, session, archive)
            return scene_view(archive, session)

    return router
