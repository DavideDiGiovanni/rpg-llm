import json
import logging
import re
from datetime import UTC, datetime
from functools import partial
from typing import Any, Callable

from app.core.models import ProjectDataError, Session, Slug
from app.core.storage import Project
from app.i18n import AppError
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, ProviderError, Settings, generate_chat
from app.llm.tokens import estimate_tokens
from app.memories.narrator import memory_context
from app.memories.scene_analysis import analyze_scene_memories
from app.scenes.context import OUT_OF_GAME_TAG, ContextError
from app.world.knowledge import knowledge_section
from app.world.offscreen import OffscreenAction
from app.world.state import analyze_scene_world, world_context


logger = logging.getLogger(__name__)

OPENING_INSTRUCTIONS = """Scrivi soltanto una breve apertura della scena. Adatta il testo base, se presente,
alla data, al momento della giornata e alle condizioni del giorno indicate nel contesto. Per il meteo, l'ora e la
stagione valgono i dati del giorno. Conserva gli altri fatti dell'apertura e quelli già stabiliti nella campagna.
Ambienta l'apertura nel luogo scelto per questa scena, indicato nella richiesta. Se lo stato del mondo,
gli eventi o i ricordi collocano altrove il personaggio del giocatore o un PNG della scena, quella posizione
vale per ciò che è successo prima dell'apertura. Descrivi il luogo scelto e ciò che si può osservare da lì.
Nomina il momento della giornata nella prosa, per esempio «la luce del mattino». Rendi percepibili il meteo
e la sensazione di caldo o freddo attraverso i dettagli della scena. Al chiuso usa ciò che si può osservare o sentire da lì.
Se il testo base è vuoto, descrivi brevemente il luogo e la situazione iniziale a partire dal contesto.
Lascia al giocatore la prima azione, le sue parole, i suoi pensieri e le sue decisioni.
Qui sei tu a scrivere l'apertura: la regola che la tratta come già avvenuta vale per i turni successivi."""

PASS_TURN_INSTRUCTIONS = """Il giocatore passa il turno fuori gioco: il suo personaggio resta in scena senza intervenire.
Riparti dall'ultimo istante narrato e fai proseguire la scena per un breve tratto. I PNG presenti parlano, agiscono
e reagiscono tra loro o verso il personaggio del giocatore secondo i loro obiettivi e ciò che sanno. Se non ci sono PNG,
fai andare avanti il mondo con un evento o un cambiamento coerente con la situazione. Il personaggio del giocatore
non parla, non agisce e non ha pensieri o reazioni narrate. Chiudi in un punto naturale in cui il giocatore può intervenire."""

OUT_OF_GAME_INSTRUCTIONS = f"""Il giocatore ti scrive fuori gioco, come persona e non come il suo personaggio: una domanda,
un chiarimento o un'osservazione sul racconto. I messaggi segnati con {OUT_OF_GAME_TAG} sono scambi fuori gioco.
Rispondi come un master che parla al tavolo con il giocatore. Per questa risposta non valgono le regole di stile
della narrazione: scrivi testo semplice, senza corsivo, senza virgolette di dialogo e senza descrizioni d'atmosfera,
in una o due frasi dirette. Non far avanzare la scena: i PNG, il mondo e il personaggio del giocatore restano fermi.
Se il giocatore segnala un errore, riconoscilo e tienine conto nei turni successivi. Rivela lo stato nascosto solo se
il giocatore lo chiede esplicitamente. Per data, momento della giornata e meteo usa i dati della scena.
Dopo la risposta fermati: niente narrazione. Esempio: alla domanda «Quanto dista il villaggio?» rispondi
«Circa mezza giornata a piedi lungo la strada principale.»"""

OUT_OF_GAME_REMINDER = (
    "(Rispondi fuori gioco, come il master al tavolo: testo semplice, senza corsivo, una o due frasi, poi fermati.)"
)


def out_of_game_answer(text: str) -> str:
    """The first paragraph of the narrator's out-of-game answer.

    The answer is one or two sentences: a small model sometimes appends narration or repeats its instructions after it.
    """
    first = re.split(r"\n\s*\n", text.removeprefix(OUT_OF_GAME_TAG).strip(), maxsplit=1)[0].strip()
    return text if first.startswith("*") else first


CHARACTER_ENTRANCE_INSTRUCTIONS = """Fai entrare in scena adesso {names}. Riparti dall'ultimo istante narrato
e dai fatti già stabiliti. Mostra l'ingresso con un dettaglio osservabile, un gesto o una battuta adatta alla situazione.{together}
Chi entra è stato assente fino a questo momento. Rispetta ciò che sanno i nuovi arrivati e chi è già in scena.
La richiesta è fuori gioco. Lascia al giocatore le azioni, le parole, le intenzioni e le reazioni del suo personaggio."""

ENTRANCE_AFTER_PLAYER_INSTRUCTIONS = """Rispondi prima all'azione del giocatore nel suo ultimo messaggio. Poi, nella stessa risposta,
fai entrare in scena {names}. Mostra l'ingresso con un dettaglio osservabile, un gesto o una battuta adatta alla situazione.{together}
Chi entra era assente durante l'azione del giocatore. Rispetta ciò che sanno i nuovi arrivati e chi è già in scena.
Lascia al giocatore le azioni, le parole, le intenzioni e le reazioni del suo personaggio."""

CHARACTER_EXIT_INSTRUCTIONS = """Fai uscire di scena adesso {names}. Riparti dall'ultimo istante narrato
e dai fatti già stabiliti, e mostra l'uscita nel modo coerente con la situazione: chi si sta addormentando si addormenta,
chi è ferito o sfinito può perdere i sensi, chi ha un motivo per andarsene se ne va con un gesto o una battuta di congedo.
Non farlo alzare e andare via se la situazione non lo porta a farlo.
Dopo questa risposta {names} non prende più parte alla scena: chi resta non gli si rivolge più come se potesse rispondere.
La richiesta è fuori gioco. Lascia al giocatore le azioni, le parole, le intenzioni e le reazioni del suo personaggio."""

GROUP_INSTRUCTIONS = """ Presentali insieme, nello stesso momento e nella stessa situazione, in modo coerente
con i loro ruoli e rapporti, senza farli arrivare uno dopo l'altro."""


def group_text(template: str, names: list[str]) -> str:
    joined = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} e {names[-1]}"
    return template.format(names=joined, together=GROUP_INSTRUCTIONS if len(names) > 1 else "")


def recorded_state(project: Project, session: Session, settings: Settings) -> str:
    """What the narrator receives from the campaign: the world state and the NPCs' memories."""
    sections = []
    budget = min(1024, settings.game.options.num_ctx // 10)
    for name, build in (("world state", world_context), ("memories", memory_context)):
        try:
            sections.append(build(project, session, budget))
        except (ProjectDataError, OSError) as error:
            logger.warning("Could not load %s for scene %s. %s", name, session.id, error)
    return "\n\n".join(section for section in sections if section)


def scene_prompt(
    project: Project, session: Session, recorded: str, settings: Settings, *,
    entering: list[Slug] | None = None, leaving: list[Slug] | None = None,
) -> str:
    scene = project.prompt(session, settings.language, entering=entering or (), leaving=leaving or ())
    present = [
        character for character in session.characters
        if character not in session.character_exits or character in (leaving or ())
    ]
    try:
        knowledge = knowledge_section(project, session, present)
    except (ProjectDataError, OSError) as error:
        logger.warning("Could not load what the characters know of each other for scene %s. %s", session.id, error)
        knowledge = ""
    return "\n\n".join(part for part in (scene, knowledge, recorded) if part)


def adapt_opening(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
    session: Session, opening: str, actions: list[OffscreenAction] | None = None,
) -> str:
    settings = read_settings()
    system = scene_prompt(project, session, recorded_state(project, session, settings), settings)
    location = " › ".join(project.scene_location_names(session))
    if actions:
        changes = json.dumps([action.model_dump() for action in actions], ensure_ascii=False)
        system += (
            "\n\n# Azioni confermate prima dell'apertura\n"
            "Sono già avvenute. Le loro conseguenze aggiornano lo stato precedente. "
            "Rispetta chi ne è a conoscenza.\n" + changes
        )
    messages: list[ChatMessage] = [
        {"role": "system", "content": f"{system}\n\n# Compito per l'apertura\n{OPENING_INSTRUCTIONS}"},
        {"role": "user", "content": f"# Luogo scelto per questa apertura\n{location}\n\n# Testo base del luogo\n\n{opening}"},
    ]
    if estimate_tokens(messages) > settings.game.options.num_ctx - settings.game.options.num_predict:
        raise ContextError("error.opening.context_too_small")
    result = generate_chat(provider_factory(settings.game), messages)
    if result.done_reason == "length":
        raise ProviderError("error.opening.truncated")
    if not result.content.strip():
        raise ProviderError("error.opening.empty")
    return result.content.strip()


def record_summary(project: Project, session_id: Slug, record: dict[str, Any]) -> None:
    """Keep a compaction summary of the Memory profile among the training data."""
    record_analysis(project, {
        "time": datetime.now(UTC).isoformat(timespec="seconds"), "session": session_id, **record,
    }, collecting=True)


def consolidate_scene(
    project: Project, provider_factory: Callable[[GameProfile], ChatProvider],
    session_id: Slug, settings: Settings, message_limit: int,
) -> None:
    """Propose memories and world changes for the turns about to be summarized.

    During regeneration, message_limit excludes the reply being replaced.
    A failure leaves those turns to the summary, so the turn goes on.
    """
    analysis = [
        (f"memories of {character}", partial(
            analyze_scene_memories, language=settings.language, character=character,
            collecting=settings.memory_data_collection, voice=settings.memory_voice,
        ))
        for character in project.read(session_id).characters
    ]
    analysis.append(("world state", partial(
        analyze_scene_world, language=settings.language, collecting=settings.memory_data_collection,
    )))
    for name, analyze in analysis:
        try:
            analyze(project, session_id, settings.memory, provider_factory, message_limit=message_limit)
        except (AppError, OSError) as error:
            logger.warning("Could not update %s before compacting scene %s. %s", name, session_id, error)
