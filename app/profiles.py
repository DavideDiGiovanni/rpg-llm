import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.memories import (
    ARCHIVE_LOCK,
    UNREADABLE_ANALYSIS,
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryReview,
    MemoryState,
    ProfileVersion,
    append_memory_log,
    current_profile,
    read_archive,
    save_archive,
    scene_view,
)
from app.provider import ChatMessage, ChatProvider, GameProfile, ProviderError, Settings, generate_structured_chat
from app.storage import FIRST_HEADING, Project, Session, Slug

PROFILE_MEMORY_LIMIT = 40
ProfileText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=700)]


class ProfileProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sezione: Literal["chi_e_ora", "rapporto"]
    # Required, so that structured output always fills it in.
    persona: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]
    testo: ProfileText
    ricordi: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=1, max_length=6)]


class ProfileAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposte: Annotated[list[ProfileProposal], Field(max_length=4)]


class ManualProfile(BaseModel):
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    text: ProfileText


PROFILE_SCHEMA = ProfileAnalysis.model_json_schema()
PROFILE_INSTRUCTIONS = """Aggiorna il profilo del PNG indicato in una campagna di gioco di ruolo.
Ricevi la scheda di base, il profilo in vigore e i ricordi approvati del PNG, numerati.
Proponi soltanto le sezioni che i ricordi cambiano davvero, al massimo quattro:
- chi_e_ora: chi è il PNG adesso, in due-cinque frasi. Descrivi carattere, umore duraturo,
  abitudini, paure e obiettivi cambiati rispetto alla scheda di base. Descrivi tratti stabili,
  non singoli episodi. Lascia persona vuota.
- rapporto: cosa pensa e prova il PNG verso una persona che conosce, in una-tre frasi.
  In persona scrivi il nome con cui il PNG la conosce, oppure una breve descrizione se non ne
  conosce il nome. Le parole giocatore, user e narratore non sono persone.
Ogni proposta riscrive per intero la sezione e sostituisce il testo in vigore: conserva ciò che resta vero.
In ricordi elenca i numeri dei ricordi che motivano la proposta. Usa solo fatti presenti nei
ricordi e nella scheda.
Per ogni persona che compare nei ricordi e non ha ancora un rapporto in vigore, proponi il rapporto.
Aggiorna un rapporto in vigore quando nuovi ricordi cambiano ciò che il PNG pensa di quella persona.
Per chi_e_ora una reazione momentanea non basta: proponilo quando un episodio lascia il segno,
come un'aggressione, un lutto o un tradimento, oppure quando più ricordi mostrano lo stesso cambiamento.
Scrivi in italiano, in terza persona, secondo ciò che il PNG sa. Se nulla cambia, restituisci {"proposte":[]}."""


def profile_messages(npc: str, sheet: str, archive: MemoryArchive) -> tuple[list[ChatMessage], list[str]]:
    """Build the request and return the memory ids in the order the model sees them, numbered from 1."""
    approved = [entry for entry in archive.entries if entry.status == "approved"][-PROFILE_MEMORY_LIMIT:]
    profile = current_profile(archive)
    sources = {
        "png": npc,
        "scheda_di_base": sheet,
        "profilo_in_vigore": {
            "chi_e_ora": next((version.text for version in profile if version.person is None), ""),
            "rapporti": {version.person: version.text for version in profile if version.person is not None},
        },
        "ricordi": [
            {"numero": number, "testo": entry.text, "fonte": entry.source}
            for number, entry in enumerate(approved, start=1)
        ],
    }
    messages: list[ChatMessage] = [
        {"role": "system", "content": PROFILE_INSTRUCTIONS},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]
    return messages, [entry.id for entry in approved]


def profile_version_id(person: str | None, text: str, origin: str) -> str:
    return sha256(json.dumps([person, text, origin], ensure_ascii=False).encode("utf-8")).hexdigest()


def profile_versions(
    analysis: ProfileAnalysis, memory_ids: list[str], archive: MemoryArchive,
) -> tuple[list[ProfileVersion], list[dict[str, Any]]]:
    """Turn the model's proposals into pending versions and describe the outcome of each."""
    in_force = {version.person: " ".join(version.text.split()) for version in current_profile(archive)}
    known = {version.id for version in archive.profile}
    now = datetime.now(UTC)
    versions: list[ProfileVersion] = []
    outcomes: list[dict[str, Any]] = []
    for proposal in analysis.proposte:
        person = (proposal.persona or None) if proposal.sezione == "rapporto" else None
        cited = [memory_ids[number - 1] for number in dict.fromkeys(proposal.ricordi) if number <= len(memory_ids)]
        identifier = profile_version_id(person, proposal.testo, "model")
        if proposal.sezione == "rapporto" and person is None:
            reason = "Un rapporto deve indicare la persona."
        elif not cited:
            reason = "La proposta non cita ricordi approvati."
        elif in_force.get(person) == " ".join(proposal.testo.split()):
            reason = "Il testo coincide con quello in vigore."
        elif identifier in known:
            reason = "La proposta è già nell'archivio."
        else:
            versions.append(ProfileVersion(
                id=identifier, person=person, text=proposal.testo, memories=cited, origin="model", created_at=now,
            ))
            known.add(identifier)
            outcomes.append({"person": person, "outcome": "accepted"})
            continue
        outcomes.append({"person": person, "outcome": "rejected", "reason": reason})
    return versions, outcomes


def profiles_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/profile")
    running: set[tuple[str, str]] = set()

    def npc_of(session: Session) -> tuple[str, str]:
        sheet = FIRST_HEADING.sub("", project.card(session.world, "characters", session.character), count=1).strip()
        return project.npc_name(session), sheet

    @router.post("/analyze")
    def analyze_profile(session_id: Slug) -> MemoryAnalysisResult:
        session = project.read(session_id)
        key = (session.campaign, session.character)
        with ARCHIVE_LOCK:
            if key in running:
                raise HTTPException(status_code=409, detail="Un aggiornamento del profilo è già in corso per questo PNG.")
            archive = read_archive(project, session)
            if not any(entry.status == "approved" for entry in archive.entries):
                raise HTTPException(status_code=422, detail="Approva almeno un ricordo prima di aggiornare il profilo.")
            running.add(key)
        try:
            npc, sheet = npc_of(session)
            profile = read_settings().memory
            messages, memory_ids = profile_messages(npc, sheet, archive)
            result = generate_structured_chat(provider_factory(profile), messages, PROFILE_SCHEMA)
            record = {"time": datetime.now(UTC).isoformat(timespec="seconds"), "task": "profile",
                      "session": session_id, "npc": npc, "model": profile.model,
                      "done_reason": result.done_reason, "response": result.content}
            if result.done_reason == "length":
                append_memory_log(project, record)
                raise ProviderError("La risposta di Memoria è stata troncata. Aumenta il limite di generazione del profilo.")
            try:
                analysis = ProfileAnalysis.model_validate_json(result.content)
            except ValidationError as error:
                append_memory_log(project, record)
                raise ProviderError(UNREADABLE_ANALYSIS) from error
            with ARCHIVE_LOCK:
                latest = read_archive(project, session)
                versions, outcomes = profile_versions(analysis, memory_ids, latest)
                append_memory_log(project, {**record, "proposals": outcomes})
                if versions:
                    latest.profile.extend(versions)
                    save_archive(project, session, latest)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)
        finally:
            with ARCHIVE_LOCK:
                running.discard(key)

    @router.post("/manual")
    def edit_profile(session_id: Slug, edit: ManualProfile) -> MemoryState:
        session = project.read(session_id)
        with ARCHIVE_LOCK:
            archive = read_archive(project, session)
            now = datetime.now(UTC)
            archive.profile.append(ProfileVersion(
                id=profile_version_id(edit.person, edit.text, f"manual {now.isoformat()}"), person=edit.person,
                text=edit.text, origin="manual", status="approved", created_at=now,
            ))
            save_archive(project, session, archive)
            return scene_view(archive, session)

    @router.put("/{version_id}")
    def review_profile(session_id: Slug, version_id: Slug, review: MemoryReview) -> MemoryState:
        session = project.read(session_id)
        with ARCHIVE_LOCK:
            archive = read_archive(project, session)
            version = next((version for version in archive.profile if version.id == version_id), None)
            if version is None:
                raise HTTPException(status_code=404, detail="Versione del profilo non trovata.")
            if version.status == "dismissed" and review.status != "dismissed":
                raise HTTPException(status_code=409, detail="Questa proposta è già stata scartata.")
            if version.status != review.status:
                version.status = review.status
                if review.status == "approved":
                    archive.profile.remove(version)
                    archive.profile.append(version)
                save_archive(project, session, archive)
            return scene_view(archive, session)

    return router
