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


# Measured on the memories of nine scenes: a memory shared at least 0.15 of its content words with the messages around
# the one it cites; one that shares almost none tells something else.
ANCHORED_SHARE = 0.08
# A memory up to twice its limit is kept, cut at the end of a sentence, rather than lost.
TOLERATED_LENGTH = 2


def anchored(text: str, session: Session, index: int) -> bool:
    """Whether the memory shares words with the cited message or those just around it."""
    words = content_words(text)
    if not words:
        return True
    window = " ".join(message.content for message in session.messages[max(0, index - 3):index + 2])
    return len(words & content_words(window)) / len(words) >= ANCHORED_SHARE


def cut_to_length(text: str, limit: int) -> str:
    """Cut a text to the limit at the end of its last whole sentence, else at its last whole word."""
    head = text[:limit]
    end = max(head.rfind(mark) for mark in (". ", "! ", "? ", ".» ", "»."))
    if end >= limit // 2:
        return head[:end + 1].rstrip()
    return head[:head.rfind(" ")].rstrip(" ,;:") + "…" if " " in head else head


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
