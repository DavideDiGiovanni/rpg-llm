import re

from app.core.models import Session
from app.core.storage import Project
from app.i18n import Language
from app.memories.models import MemoryEntry, MemoryEvidence, MemoryProposal, memory_id
from app.scenes.transcript import STORED_QUOTE_LENGTH, copies_words, find_quote, locate_quote
from app.world.aliases import alias_pattern, name_key, player_alias_keys, read_aliases


QUOTE_CORRECTION = "Copia un passaggio continuo e identico di un messaggio del narratore e usa il suo message_number."
FIRSTHAND = {"it": "vissuto in prima persona", "en": "experienced firsthand"}
SECOND_PERSON = re.compile(r"(?<!\w)(?:tu|te|ti|tuo|tua|tuoi|tue|you|your|yours)(?!\w)", re.IGNORECASE)
NARRATOR_SOURCE = re.compile(r"narrat|ricord|memor", re.IGNORECASE)


class UnverifiedMemory(Exception):
    """A rejected proposal; its message goes to the memory log, and the correction to the model's second attempt.

    The check is a stable key that names the failed check in the logs and the training data.
    """

    def __init__(self, message: str, correction: str = QUOTE_CORRECTION, *, check: str) -> None:
        super().__init__(message)
        self.correction = correction
        self.check = check


class HeuristicMemory(UnverifiedMemory):
    """A proposal failing a check on its wording: discarded in play, flagged while collecting training data."""


class UnsupportedMemory(HeuristicMemory):
    pass


def unused_player_names(
    project: Project, session: Session, player_name: str, start: int, end: int, known: list[MemoryEntry],
) -> re.Pattern[str] | None:
    """Other player-card names unsupported by the transcript or the NPC's approved memories."""
    other_names = {name_key(entry.name) for entry in project.cast(session.world, "players") if entry.id != session.player}
    if not other_names:
        return None
    aliases = read_aliases(project, session.world, session.campaign)
    current = player_alias_keys(aliases, session.player, player_name)
    observed = " ".join([
        *current,
        *(name_key(message.content) for message in session.messages[start:end] if message.in_story),
        *(name_key(entry.text) for entry in known if entry.status == "approved"),
    ])
    unused = []
    for name in sorted(other_names - current):
        pattern = alias_pattern([name])
        if pattern and not pattern.search(observed):
            unused.append(name)
    return alias_pattern(unused)


def validate_proposal(
    proposal: MemoryProposal, session: Session, npc: str, start: int, end: int, *, collecting: bool = False,
) -> MemoryEntry:
    """The memory a proposal gives once its evidence checks out.

    A failed heuristic check rejects the proposal; while collecting training data it flags the memory instead.
    """
    flagged_by: str | None = None

    def heuristic(error: HeuristicMemory) -> None:
        nonlocal flagged_by
        if not collecting:
            raise error
        flagged_by = flagged_by or error.check

    name = rf"(?<!\w){re.escape(npc)}(?!\w)"
    not_known = name + (
        r"\s+(?:non\s+(?:(?:ha|aveva)\s+)?(?:sent\w*|ud\w*|conosc\w*|sa\b|sap\w*|"
        r"ved\w*|vist\w*|apprend\w*|appres\w*)|(?:è|era)\s+(?:assente|ignar\w*)|"
        r"resta\s+all['’]oscuro|(?:did not|didn['’]t|does not|doesn['’]t)\s+(?:hear|see|know|learn|notice)\b|"
        r"(?:has not|hasn['’]t|had not|hadn['’]t)\s+(?:heard|seen|known|learned|learnt|noticed)\b|"
        r"(?:is|was|remains?|remained)\s+(?:absent|unaware)\b)"
    )
    if SECOND_PERSON.search(proposal.text):
        heuristic(HeuristicMemory(
            "Il ricordo si rivolge al giocatore in seconda persona.",
            "Al posto di tu, te o ti usa il nome del personaggio del giocatore o una breve descrizione.",
            check="second_person",
        ))
    if NARRATOR_SOURCE.search(proposal.source):
        heuristic(HeuristicMemory(
            "La fonte deve dire come il PNG ha appreso il fatto, senza il narratore.",
            "In source scrivi come il PNG ha saputo il fatto, per esempio «vissuto in prima persona» o «detto da Milo».",
            check="narrator_source",
        ))
    if len(proposal.evidence) != 1:
        raise UnverifiedMemory(
            "Ogni ricordo proposto deve avere una sola citazione che lo giustifichi.", check="evidence_count",
        )
    evidence = proposal.evidence[0]
    index = evidence.message_number - 1
    if not start <= index < end or not session.messages[index].narrated:
        raise UnverifiedMemory(
            "Il modello Memoria ha citato un messaggio fuori dai nuovi turni del narratore.", check="message_range",
        )
    found = find_quote(session, evidence.message_number, evidence.quote, start, end)
    if found is None:
        raise UnverifiedMemory(
            "Il modello Memoria ha citato un passaggio che non coincide con la trascrizione.", check="quote_mismatch",
        )
    index, passage = found
    content = session.messages[index].content
    if re.search(not_known, passage, re.IGNORECASE):
        heuristic(UnsupportedMemory(
            f"La citazione afferma che {npc} non conosce il fatto.",
            f"Ricorda solo ciò che {npc} ha percepito o vissuto.",
            check="not_known",
        ))
    if copies_words(proposal.text, content):
        heuristic(HeuristicMemory(
            "Il ricordo ricopia la narrazione invece di riassumere il fatto.",
            "In text riassumi il fatto con parole nuove, in una frase breve al passato prossimo.",
            check="copied_words",
        ))
    return MemoryEntry(
        text=proposal.text,
        source=proposal.source,
        intensity=proposal.intensity,
        evidence=[MemoryEvidence(message_number=index + 1, quote=passage[:STORED_QUOTE_LENGTH])],
        id=memory_id(proposal.text),
        session=session.id,
        message_numbers=[index + 1],
        story_date=session.date_at(index + 1),
        flagged_by=flagged_by,
    )


def copied_source(entry: MemoryEntry, session: Session) -> bool:
    """Whether the source is a piece of narration: in parentheses, naming a message or found in the quoted message."""
    source = entry.source.strip()
    if (source.startswith("(") and source.endswith(")")) or re.search(r"\d|messagg|message", source, re.IGNORECASE):
        return True
    return any(locate_quote(source, session.messages[number - 1].content) for number in entry.message_numbers)


def plain_source(entry: MemoryEntry, session: Session, language: Language) -> None:
    """Replace a source copied from the narration, or naming a message, with the firsthand source."""
    if copied_source(entry, session):
        entry.source = FIRSTHAND[language]
