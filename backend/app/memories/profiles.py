import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from typing import Annotated, Any, Callable, Iterable, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.models import Session, Slug, scene_character
from app.core.schemas import ProposalReview
from app.core.storage import Project, without_title
from app.core.tasks import CLAIMS
from app.i18n import WRITTEN_IN, AppError, Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, MemoryVoice, Settings
from app.llm.structured import ask_structured, json_request
from app.memories.archive import ARCHIVE_LOCK, current_profile, locked_archive, read_archive, save_archive, scene_view
from app.memories.models import MemoryAnalysisResult, MemoryArchive, MemoryEntry, MemoryState, ProfileVersion
from app.training.collection import append_review
from app.world.aliases import PersonView, add_placeholder, alias_owners, campaign_people, name_key, read_aliases
from app.world.knowledge import prior_knowledge, public_face


PROFILE_MEMORY_LIMIT = 40
# A person named through the NPC, such as «mio padre»: the same words would name someone else for another NPC.
# A capitalized word after it is a name, as in «Mia Rossi».
RELATIVE_PERSON = re.compile(
    r"^(?i:(?:il|lo|la|i|gli|le|the)\s+)?(?i:mio|mia|miei|mie|tuo|tua|suo|sua|suoi|sue|my|your|his|her|their)\s+[^\W\d_A-ZÀ-Þ]",
)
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


class ProfileReview(ProposalReview):
    expected_text: str | None = None


PROFILE_SCHEMA = ProfileAnalysis.model_json_schema()
PROFILE_INSTRUCTIONS = """Aggiorna il profilo del PNG indicato in una campagna di gioco di ruolo.
Ricevi la scheda di base, il profilo in vigore e i ricordi approvati del PNG, numerati. Un ricordo con
nuovo uguale a true non ha ancora contribuito al profilo in vigore; gli altri sono già considerati.
Proponi soltanto le sezioni che i ricordi nuovi cambiano davvero, al massimo quattro:
- chi_e_ora: chi è il PNG adesso, in due-cinque frasi. Descrivi carattere, umore duraturo,
  abitudini, paure e obiettivi cambiati rispetto alla scheda di base. Descrivi tratti stabili,
  non singoli episodi. Lascia persona vuota.
- rapporto: che cosa pensa e prova il PNG verso una persona che conosce, in una-tre frasi: fiducia,
  simpatia o diffidenza, ciò che si aspetta da lei e le sue riserve. È un giudizio, non una cronaca:
  non raccontare gli episodi, che restano nei ricordi, ma ciò che hanno lasciato nel PNG. Scrivilo al
  presente, come ciò che il PNG prova ora: «si sente rispettata da lui», non «ha apprezzato che lui…».
  In persona, se la persona è tra persone_note, scrivi uno dei suoi nomi. Altrimenti scrivi il nome con
  cui il PNG la conosce; se non ha un nome, legala a una persona che ce l'ha, nella forma «ruolo di Nome»,
  come «padre di Lia» o «moglie di Berto». Non scrivere mai «mio padre» o «sua madre» e non usare
  descrizioni lunghe: il legame con il PNG va nel testo, come «Mi fido di mio padre».
  Le parole giocatore, user e narratore non sono persone.
sapeva_già_di dice ciò che il PNG sapeva per sentito dire di alcune persone prima dei ricordi: i ricordi
con loro non sono una prima conoscenza, e il rapporto parte da ciò che il PNG ne sapeva.
Ogni proposta riscrive per intero la sezione e sostituisce il testo in vigore: conserva ciò che resta
vero, togli ciò che non lo è più e condensa invece di aggiungere frasi. Non riscrivere una sezione per
riformularla: se i ricordi nuovi non cambiano ciò che dice, lasciala com'è.
Scrivi al massimo 1.000 caratteri in testo. In ricordi elenca fino a 10 numeri dei ricordi che motivano
la proposta, tra cui almeno un ricordo nuovo. Usa solo fatti presenti nei ricordi e nella scheda.
Per ogni persona con cui il PNG ha avuto un'interazione significativa nei ricordi nuovi e che non ha
ancora un rapporto in vigore, proponi il rapporto.
Per chi_e_ora una reazione momentanea non basta: proponilo quando un episodio lascia il segno,
come un'aggressione, un lutto o un tradimento, oppure quando più ricordi mostrano lo stesso cambiamento.
{voice}
Scrivi secondo ciò che il PNG sa. Se nulla cambia, restituisci {{"proposte":[]}}."""
PROFILE_VOICES: dict[MemoryVoice, str] = {
    "third": "Scrivi in terza persona.",
    "first": (
        "Scrivi in prima persona, come il PNG che parla di sé: «Sono più diffidente di un tempo», «Mi fido di "
        "Milo, ma…». Chiama le altre persone per nome e non usare mai «tu», «te» o «ti»."
    ),
}


def profile_memories(archive: MemoryArchive) -> list[MemoryEntry]:
    """The latest approved memories, those the profile analysis reads."""
    return [entry for entry in archive.entries if entry.status == "approved"][-PROFILE_MEMORY_LIMIT:]


def considered_memories(archive: MemoryArchive) -> set[str]:
    """The memories cited by the profile in force: those that have already shaped it."""
    return {memory for version in current_profile(archive) for memory in version.memories}


def profile_messages(
    npc: str, sheet: str, archive: MemoryArchive, language: Language, voice: MemoryVoice = "third",
    people: list[PersonView] | None = None, prior_knowledge: dict[str, str] | None = None,
) -> tuple[list[ChatMessage], list[str]]:
    """Build the request and return the memory ids in the order the model sees them, numbered from 1."""
    approved = profile_memories(archive)
    profile = current_profile(archive)
    considered = considered_memories(archive)
    sources = {
        "png": npc,
        "scheda_di_base": sheet,
        "persone_note": [person.aliases for person in people or [] if person.aliases and npc not in person.aliases],
        **({"sapeva_già_di": prior_knowledge} if prior_knowledge else {}),
        "profilo_in_vigore": {
            "chi_e_ora": next((version.text for version in profile if version.person is None), ""),
            "rapporti": {version.person: version.text for version in profile if version.person is not None},
        },
        "ricordi": [
            {"numero": number, "testo": entry.text, "fonte": entry.source, "nuovo": entry.id not in considered}
            for number, entry in enumerate(approved, start=1)
        ],
    }
    messages: list[ChatMessage] = json_request(f"{PROFILE_INSTRUCTIONS.format(voice=PROFILE_VOICES[voice])}\n{WRITTEN_IN[language]}", sources)
    return messages, [entry.id for entry in approved]


def profile_version_id(person: str | None, text: str, origin: str) -> str:
    return sha256(json.dumps([person, text, origin], ensure_ascii=False).encode("utf-8")).hexdigest()


def known_person(person: str, people: Iterable[str], owners: dict[str, PersonView]) -> str:
    """The spelling of a known person the name stands for, matched by name or by a campaign alias; else the name."""
    owner = owners.get(name_key(person))
    for known in people:
        if name_key(known) == name_key(person) or (owner is not None and owners.get(name_key(known)) is owner):
            return known
    return person


def profile_versions(
    analysis: ProfileAnalysis, memory_ids: list[str], archive: MemoryArchive,
    owners: dict[str, PersonView] | None = None, voice: MemoryVoice = "third",
) -> tuple[list[ProfileVersion], list[dict[str, Any]]]:
    """Turn the model's proposals into pending versions and describe the outcome of each.

    A relationship takes the spelling of the one in force for the same person, so it replaces it.
    """
    in_force = {version.person: " ".join(version.text.split()) for version in current_profile(archive)}
    people = [person for person in in_force if person is not None]
    considered = considered_memories(archive)
    known = {version.id for version in archive.profile}
    now = datetime.now(UTC)
    versions: list[ProfileVersion] = []
    outcomes: list[dict[str, Any]] = []
    for proposal in analysis.proposte:
        person = (proposal.persona or None) if proposal.sezione == "rapporto" else None
        if person is not None:
            person = known_person(person, people, owners or {})
        cited = [memory_ids[number - 1] for number in dict.fromkeys(proposal.ricordi) if number <= len(memory_ids)]
        identifier = profile_version_id(person, proposal.testo, "model")
        if proposal.sezione == "rapporto" and person is None:
            reason = "Un rapporto deve indicare la persona."
        elif person is not None and RELATIVE_PERSON.match(person):
            reason = "La persona è indicata in relazione al PNG."
        elif not cited:
            reason = "La proposta non cita ricordi approvati."
        elif considered.issuperset(cited):
            reason = "La proposta non cita ricordi nuovi."
        elif in_force.get(person) == " ".join(proposal.testo.split()):
            reason = "Il testo coincide con quello in vigore."
        elif identifier in known:
            reason = "La proposta è già nell'archivio."
        else:
            versions.append(ProfileVersion(
                id=identifier, person=person, text=proposal.testo, memories=cited, origin="model", created_at=now,
                voice=voice,
            ))
            known.add(identifier)
            outcomes.append({"person": person, "outcome": "accepted", "id": identifier})
            continue
        outcomes.append({"person": person, "outcome": "rejected", "reason": reason})
    return versions, outcomes


def profiles_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter(prefix="/api/sessions/{session_id}/memories/profile")

    def npc_of(session: Session, character: Slug, language: Language) -> tuple[str, str]:
        sheet = without_title(project.card(session.world, "characters", character, language))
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
            # Without new memories the profile in force already says all they say.
            if considered_memories(archive).issuperset(entry.id for entry in profile_memories(archive)):
                return MemoryAnalysisResult(**scene_view(archive, session).model_dump())
            settings = read_settings()
            npc, sheet = npc_of(session, character, settings.language)
            profile = settings.memory
            people = campaign_people(project, session.world, read_aliases(project, session.world, session.campaign))
            knower = public_face(project, session.world, "characters", character)
            others = [entry.id for entry in project.cast(session.world, "characters") if entry.id != character]
            messages, memory_ids = profile_messages(
                npc, sheet, archive, settings.language, settings.memory_voice, people,
                prior_knowledge(project, session.world, knower, others),
            )
            owners = alias_owners(people)
            analysis, record = ask_structured(
                project, provider_factory, profile, messages, PROFILE_SCHEMA, ProfileAnalysis,
                {"task": "profile", "session": session_id, "npc": npc, "character": character},
                collecting=settings.memory_data_collection,
            )
            with ARCHIVE_LOCK:
                latest = read_archive(project, session, character)
                versions, outcomes = profile_versions(analysis, memory_ids, latest, owners, settings.memory_voice)
                record_analysis(project, {**record, "proposals": outcomes}, collecting=settings.memory_data_collection)
                if versions:
                    latest.profile.extend(versions)
                    save_archive(project, session, latest, character)
            rejected = sum(outcome["outcome"] == "rejected" for outcome in outcomes)
            return MemoryAnalysisResult(**scene_view(latest, session).model_dump(), rejected_proposals=rejected)

    @router.post("/manual")
    def edit_profile(session_id: Slug, edit: ManualProfile, character: Slug | None = None) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            now = datetime.now(UTC)
            archive.profile.append(ProfileVersion(
                id=profile_version_id(edit.person, edit.text, f"manual {now.isoformat()}"), person=edit.person,
                text=edit.text, origin="manual", status="approved", created_at=now,
            ))
            save_archive(project, session, archive, character)
            state = scene_view(archive, session)
        if edit.person:
            add_placeholder(project, session.world, session.campaign, edit.person)
        return state

    @router.put("/{version_id}")
    def review_profile(
        session_id: Slug, version_id: Slug, review: ProfileReview, character: Slug | None = None,
    ) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            version = find_version(archive, version_id)
            if version.status == "dismissed" and review.status != "dismissed":
                raise AppError("error.proposal.dismissed", status_code=409)
            if review.status == "approved" and review.expected_text is not None and review.expected_text != version.text:
                raise AppError("error.profile.proposal_changed", status_code=409)
            changed = version.status != review.status
            if changed:
                version.status = review.status
                if review.status == "approved":
                    archive.profile.remove(version)
                    archive.profile.append(version)
                save_archive(project, session, archive, character)
            state = scene_view(archive, session)
        if changed and version.origin == "model" and read_settings().memory_data_collection:
            append_review(
                project, session=session.id, character=character, entry_id=version.id, by="tester",
                decision=review.status, task="profile", model_text=version.proposed_text or version.text,
                text=version.text, person=version.person,
            )
        if review.status == "approved" and version.person:
            add_placeholder(project, session.world, session.campaign, version.person)
        return state

    @router.patch("/{version_id}")
    def edit_profile_proposal(
        session_id: Slug, version_id: Slug, edit: ProfileEdit, character: Slug | None = None,
    ) -> MemoryState:
        with locked_archive(project, session_id, character) as (session, character, archive):
            version = find_version(archive, version_id)
            if version.status != "pending":
                raise AppError("error.profile.proposal_not_pending", status_code=409)
            if version.text != edit.text:
                version.proposed_text = version.proposed_text or version.text
                version.text = edit.text
                save_archive(project, session, archive, character)
            return scene_view(archive, session)

    return router
