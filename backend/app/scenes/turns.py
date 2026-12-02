"""Scenes in turns: the prompts of the narrator's and the NPCs' turns and the pass marker of an NPC."""

import re

from app.core.models import ProjectDataError, Session, Slug
from app.core.storage import Project, without_title
from app.i18n import Language
from app.llm.provider import Settings
from app.memories.narrator import memory_context


# An NPC with nothing to add opens its reply with a marker, in either prompt language.
PASS_MARKER = re.compile(r"^\s*\[(?:PASSA|PASS)\]\s*", re.IGNORECASE)

NARRATOR_TURN_REQUEST = "Turno del narratore."

NARRATOR_TURNS_INSTRUCTIONS = """La scena si gioca a turni. I turni dei personaggi sono etichettati con il loro nome
tra parentesi quadre: quello del giocatore e quelli dei PNG con una scheda, che giocano da soli i propri turni
e li scrivono in prima persona.
Nel tuo turno risolvi tutti i tentativi rimasti aperti dal tuo ultimo messaggio, del giocatore e dei PNG, e mostrane
gli esiti; descrivi la scena e interpreta il mondo e le comparse. Non scrivere l'etichetta del narratore."""

NARRATOR_TURNS_CAST = """Non far parlare né agire {names}: dici soltanto ciò che si percepisce di loro
e gli esiti dei loro tentativi."""

# In a scene in turns the narrator only shows an entrance: the newcomer plays right after and speaks first.
TURN_ENTRANCE_SHOWN = """Mostra soltanto l'ingresso: come appare chi entra e che cosa notano i presenti.{together}
Non far parlare né agire {names}: chi entra gioca da sé subito dopo questa risposta e la prima parola è sua.
Chi entra era assente fino a questo momento. Rispetta ciò che sanno i nuovi arrivati e chi è già in scena.
Lascia al giocatore le azioni, le parole, le intenzioni e le reazioni del suo personaggio."""

TURN_ENTRANCE_NOW = """Fai entrare in scena adesso {names}. Riparti dall'ultimo istante narrato e dai fatti già stabiliti.
La richiesta è fuori gioco. """ + TURN_ENTRANCE_SHOWN

TURN_ENTRANCE_AFTER = """Risolvi prima i tentativi rimasti aperti. Poi, nella stessa risposta,
fai entrare in scena {names}. """ + TURN_ENTRANCE_SHOWN

LEAVING_INSTRUCTIONS = """In questo turno lasci la scena: smetti di prendervi parte. Riparti dall'ultimo istante narrato
e da ciò che stai facendo, e lasciala nel modo coerente con la situazione: se ti stai addormentando ti addormenti;
se sei ferito o sfinito puoi perdere i sensi; se hai un motivo per andartene te ne vai, con un gesto o una battuta
di congedo. Non alzarti e non andartene se la situazione non ti porta a farlo. Scrivi in prima persona, come {name}.
Dopo questo turno non prendi più parte alla scena. Non passare il turno."""


def split_pass(text: str) -> tuple[str, bool]:
    """The text of an NPC turn without the pass marker, and whether the NPC passed."""
    stripped = PASS_MARKER.sub("", text, count=1)
    return stripped.strip(), stripped != text


def narrator_turns_section(names: list[str]) -> str:
    """What the narrator's prompt adds in a scene in turns, naming the NPCs who play their own turns."""
    section = f"# Scena a turni\n{NARRATOR_TURNS_INSTRUCTIONS}"
    if names:
        section += "\n" + NARRATOR_TURNS_CAST.format(names=", ".join(names))
    return section


def character_system(project: Project, session: Session, settings: Settings) -> str:
    """The part of an NPC's prompt shared by every NPC of the scene: rules, setting, who is present and the moment.

    It holds nothing of a single NPC, so the transcript that follows it is read again from the model's cache.
    """
    present = [project.npc_name(session, character) for character in session.present_characters()]
    presence = "\n".join([
        "# Presenti",
        f"- {project.player_name(session)}: il personaggio del giocatore.",
        *(f"- {name}: PNG con una scheda, gioca i propri turni." for name in present),
    ])
    sections = [
        project.prompt_rules("character_turn", settings.language),
        *project.setting_sections(session),
        presence,
        *project.player_sections(session, settings.language),
    ]
    return "\n\n".join(sections)


def character_memories(project: Project, session: Session, character: Slug, settings: Settings) -> str:
    """The NPC's profile and memories for its turn, the only ones its prompt receives."""
    try:
        return memory_context(project, session, min(1024, settings.game.options.num_ctx // 10), [character])
    except (ProjectDataError, OSError):
        return ""


def character_turn(
    project: Project, session: Session, character: Slug, memories: str, language: Language, *, leaving: bool = False,
) -> str:
    """The last part of an NPC's prompt: who it is, its card, profile and memories, and the request for its turn.

    When leaving, the turn is the NPC's exit from the scene.
    """
    name = project.npc_name(session, character)
    sections = [f"# Il tuo turno: sei {name}", without_title(project.card(session.world, "characters", character, language))]
    if memories:
        sections.append(memories)
    if leaving:
        sections.append(LEAVING_INSTRUCTIONS.format(name=name))
    else:
        sections.append(f"Scrivi adesso il turno di {name} in prima persona, come {name}, oppure passa.")
    return "\n\n".join(sections)
