from typing import Annotated, Callable

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.core.models import ProjectDataError, Session, Slug, scene_character
from app.core.storage import Project
from app.core.tasks import CLAIMS
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, read_archive, save_archive, scene_view
from app.memories.models import (
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryEntry,
    MemorySource,
    MemoryText,
    rewrite_entry,
)
from app.memories.prompts import memory_style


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
"""


def player_context(
    scenes: dict[str, Session | None], project: Project, entry: MemoryEntry, character: Slug | None,
) -> str:
    """The player's message before the cited narrator message, which often says who spoke."""
    if entry.session not in scenes:
        try:
            scenes[entry.session] = project.read(entry.session)
        except (OSError, ProjectDataError):
            scenes[entry.session] = None
    scene = scenes[entry.session]
    index = entry.evidence[0].message_number - 2
    if scene is None or not 0 <= index < len(scene.messages):
        return ""
    if character is not None and index < scene.character_starts.get(character, 0):
        return ""
    message = scene.messages[index]
    return message.content[:CONTEXT_CHARACTERS] if message.role == "user" and message.in_story else ""


def rewrite_messages(
    project: Project, npc: str, archive: MemoryArchive, character: Slug | None = None, *, style: str = "",
) -> tuple[list[ChatMessage], list[MemoryEntry]]:
    """Build the request and return the memories in the order the model sees them, numbered from 1."""
    examined = set(archive.rewrite_examined)
    proposed = {source for entry in archive.entries if entry.status == "pending" for source in entry.merged_from}
    candidates = [
        entry for entry in archive.entries
        if entry.status == "approved" and entry.evidence and entry.id not in examined | proposed
    ][-REWRITE_LIMIT:]
    scenes: dict[str, Session | None] = {}
    sources = {
        "png": npc,
        "ricordi": [
            {"numero": number, "testo": entry.text, "fonte": entry.source,
             "citazione": entry.evidence[0].quote,
             "messaggio_del_giocatore": player_context(scenes, project, entry, character)}
            for number, entry in enumerate(candidates, start=1)
        ],
    }
    messages: list[ChatMessage] = json_request(f"{REWRITE_INSTRUCTIONS}{style}", sources)
    return messages, candidates


def rewrites_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/rewrites")

    @router.post("/analyze")
    def propose_rewrites(session_id: Slug, character: Slug | None = None) -> MemoryAnalysisResult:
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MemoryAnalysisResult()
        key = ("rewrites", session.campaign, character)
        with CLAIMS.claim(key, session.campaign, "error.rewrites.running"):
            with ARCHIVE_LOCK:
                session = project.read(session_id)
                archive = read_archive(project, session, character)
            npc = project.npc_name(session, character)
            settings = read_settings()
            profile = settings.memory
            messages, candidates = rewrite_messages(
                project, npc, archive, character, style=memory_style(project, settings.language, settings.memory_voice),
            )
            if not candidates:
                return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
            analysis, record = ask_structured(
                project, provider_factory, profile, messages, REWRITE_SCHEMA, RewriteAnalysis,
                {"task": "rewrite", "session": session_id, "npc": npc, "character": character},
                collecting=settings.memory_data_collection,
            )
            proposals = {proposal.numero: proposal for proposal in analysis.riscritture}
            outcomes = []
            with ARCHIVE_LOCK:
                latest = read_archive(project, session, character)
                by_id = {entry.id: entry for entry in latest.entries}
                for number, proposal in proposals.items():
                    entry = by_id.get(candidates[number - 1].id) if number <= len(candidates) else None
                    if entry is None or entry.status != "approved":
                        outcomes.append({"number": number, "outcome": "rejected", "reason": "Ricordo non disponibile."})
                    elif (entry.text, entry.source) == (proposal.testo, proposal.fonte):
                        outcomes.append({"number": number, "outcome": "rejected", "reason": "Testo invariato."})
                    else:
                        rewrite = rewrite_entry(entry, proposal.testo, proposal.fonte, settings.memory_voice)
                        if rewrite.id not in by_id:
                            latest.entries.append(rewrite)
                        outcomes.append({"number": number, "outcome": "accepted", "id": rewrite.id})
                latest.rewrite_examined = list(dict.fromkeys(
                    [*latest.rewrite_examined, *(candidate.id for candidate in candidates)]
                ))
                record_analysis(project, {**record, "proposals": outcomes}, collecting=settings.memory_data_collection)
                save_archive(project, session, latest, character)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)

    return router
