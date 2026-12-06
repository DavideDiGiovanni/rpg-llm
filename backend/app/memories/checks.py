import re

from app.core.models import Session
from app.core.prompts import prompt_text
from app.i18n import Language
from app.memories.models import MemoryEntry
from app.scenes.transcript import locate_quote


SECOND_PERSON = re.compile(r"(?<!\w)(?:tu|te|ti|tuo|tua|tuoi|tue|you|your|yours)(?!\w)", re.IGNORECASE)
# Measured on a small model's recollections: its copies of memories already held shared 0.58–1.00 of their words with
# them, new memories at most 0.11.
SIMILAR_TO_KNOWN = 0.5
# Below this many content words two memories share words by chance, and the unification judges them instead.
SIMILAR_MIN_WORDS = 8


def content_words(text: str) -> set[str]:
    """The words of a text that carry meaning, without short function words."""
    return {word for word in re.findall(r"\w+", text.casefold()) if len(word) > 3}


def repeats_known(text: str, known: list[str]) -> bool:
    """Whether a memory mostly repeats one the character already holds: a small model copies its context."""
    words = content_words(text)
    if len(words) < SIMILAR_MIN_WORDS:
        return False
    for other in known:
        other_words = content_words(other)
        shared = words | other_words
        if shared and len(words & other_words) / len(shared) >= SIMILAR_TO_KNOWN:
            return True
    return False


def names_itself(text: str, name: str) -> bool:
    """Whether a first-person memory names its own character, which mostly means it slipped into the third person."""
    return any(
        re.search(rf"(?<!\w){re.escape(part)}(?!\w)", text, re.IGNORECASE)
        for part in name.split() if len(part) > 2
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
        entry.source = prompt_text("memory.lived", language)
