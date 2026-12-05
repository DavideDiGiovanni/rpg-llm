import re

from app.core.models import Session
from app.core.prompts import prompt_text
from app.i18n import Language
from app.memories.models import MemoryEntry
from app.scenes.transcript import locate_quote


SECOND_PERSON = re.compile(r"(?<!\w)(?:tu|te|ti|tuo|tua|tuoi|tue|you|your|yours)(?!\w)", re.IGNORECASE)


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
