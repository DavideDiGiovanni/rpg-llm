import json
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.i18n import WRITTEN_IN, AppError, Language
from app.memories import (
    ARCHIVE_LOCK,
    MemoryAnalysisResult,
    MemoryArchive,
    MemoryReview,
    MemoryState,
    ProfileVersion,
    append_memory_log,
    ask_structured,
    current_profile,
    read_archive,
    save_archive,
    scene_character,
    scene_view,
)
from app.provider import ChatMessage, ChatProvider, GameProfile, Settings
from app.storage import FIRST_HEADING, Project, Session, Slug
from app.tasks import CLAIMS

PROFILE_MEMORY_LIMIT = 40
ProfileText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=20, max_length=1000)]


class ProfileProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sezione: Literal["chi_e_ora", "rapporto"]
    # Required, so that structured output always fills it in.
    persona: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)]
    testo: ProfileText
    ricordi: Annotated[list[Annotated[int, Field(strict=True, gt=0)]], Field(min_length=1, max_length=10)]


class ProfileAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposte: Annotated[list[ProfileProposal], Field(max_length=4)]


class ManualProfile(BaseModel):
    person: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    text: ProfileText


class ProfileEdit(BaseModel):
    text: ProfileText


class ProfileReview(MemoryReview):
    expected_text: str | None = None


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
Scrivi al massimo 1.000 caratteri in testo. In ricordi elenca fino a 10 numeri dei ricordi che motivano la proposta. Usa solo fatti presenti nei
ricordi e nella scheda.
Per ogni persona con cui il PNG ha avuto un'interazione significativa nei ricordi e che non ha ancora un
rapporto in vigore, proponi il rapporto.
Aggiorna un rapporto in vigore quando nuovi ricordi cambiano ciò che il PNG pensa di quella persona.
Per chi_e_ora una reazione momentanea non basta: proponilo quando un episodio lascia il segno,
come un'aggressione, un lutto o un tradimento, oppure quando più ricordi mostrano lo stesso cambiamento.
Scrivi in terza persona, secondo ciò che il PNG sa. Se nulla cambia, restituisci {"proposte":[]}."""


def profile_messages(
    npc: str, sheet: str, archive: MemoryArchive, language: Language,
) -> tuple[list[ChatMessage], list[str]]:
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
        {"role": "system", "content": f"{PROFILE_INSTRUCTIONS}\n{WRITTEN_IN[language]}"},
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

    def npc_of(session: Session, character: Slug) -> tuple[str, str]:
        sheet = FIRST_HEADING.sub("", project.card(session.world, "characters", character), count=1).strip()
        return project.npc_name(session, character), sheet

    def find_version(archive: MemoryArchive, version_id: Slug) -> ProfileVersion:
        version = next((version for version in archive.profile if version.id == version_id), None)
        if version is None:
            raise AppError("error.profile.version_not_found", status_code=404)
        return version

    @router.post("/analyze")
    def analyze_profile(session_id: Slug, character: Slug | None = None) -> MemoryAnalysisResult:
        session = project.read(session_id)
        character = scene_character(session, character)
        if character is None:
            return MemoryAnalysisResult()
        key = ("profile", session.campaign, character)
        with CLAIMS.claim(key, session.campaign, "error.profile.update_running"):
            with ARCHIVE_LOCK:
                session = project.read(session_id)
                archive = read_archive(project, session, character)
            if not any(entry.status == "approved" for entry in archive.entries):
                raise AppError("error.profile.no_approved_memories", status_code=422)
            npc, sheet = npc_of(session, character)
            settings = read_settings()
            profile = settings.memory
            messages, memory_ids = profile_messages(npc, sheet, archive, settings.language)
            analysis, record = ask_structured(
                project, provider_factory, profile, messages, PROFILE_SCHEMA, ProfileAnalysis,
                {"task": "profile", "session": session_id, "npc": npc},
            )
            with ARCHIVE_LOCK:
                latest = read_archive(project, session, character)
                versions, outcomes = profile_versions(analysis, memory_ids, latest)
                append_memory_log(project, {**record, "proposals": outcomes})
                if versions:
                    latest.profile.extend(versions)
                    save_archive(project, session, latest, character)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)

    @router.post("/manual")
    def edit_profile(session_id: Slug, edit: ManualProfile, character: Slug | None = None) -> MemoryState:
        with ARCHIVE_LOCK:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            archive = read_archive(project, session, character)
            now = datetime.now(UTC)
            archive.profile.append(ProfileVersion(
                id=profile_version_id(edit.person, edit.text, f"manual {now.isoformat()}"), person=edit.person,
                text=edit.text, origin="manual", status="approved", created_at=now,
            ))
            save_archive(project, session, archive, character)
            return scene_view(archive, session)

    @router.put("/{version_id}")
    def review_profile(
        session_id: Slug, version_id: Slug, review: ProfileReview, character: Slug | None = None,
    ) -> MemoryState:
        with ARCHIVE_LOCK:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            archive = read_archive(project, session, character)
            version = find_version(archive, version_id)
            if version.status == "dismissed" and review.status != "dismissed":
                raise AppError("error.proposal.dismissed", status_code=409)
            if review.status == "approved" and review.expected_text is not None and review.expected_text != version.text:
                raise AppError("error.profile.proposal_changed", status_code=409)
            if version.status != review.status:
                version.status = review.status
                if review.status == "approved":
                    archive.profile.remove(version)
                    archive.profile.append(version)
                save_archive(project, session, archive, character)
            return scene_view(archive, session)

    @router.patch("/{version_id}")
    def edit_profile_proposal(
        session_id: Slug, version_id: Slug, edit: ProfileEdit, character: Slug | None = None,
    ) -> MemoryState:
        with ARCHIVE_LOCK:
            session = project.read(session_id)
            character = scene_character(session, character, required=True)
            archive = read_archive(project, session, character)
            version = find_version(archive, version_id)
            if version.status != "pending":
                raise AppError("error.profile.proposal_not_pending", status_code=409)
            if version.text != edit.text:
                version.proposed_text = version.proposed_text or version.text
                version.text = edit.text
                save_archive(project, session, archive, character)
            return scene_view(archive, session)

    return router
