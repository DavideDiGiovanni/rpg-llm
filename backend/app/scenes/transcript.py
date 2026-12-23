import re
from difflib import SequenceMatcher
from typing import Any
from unicodedata import normalize

from app.core.models import NARRATOR_SEAT, Message, Session
from app.core.storage import Project
from app.i18n import story_date_text, translate


# The stored quote is the transcript passage, which keeps the Markdown and quote marks the model drops.
STORED_QUOTE_LENGTH = 500
# Long quotes may differ from the transcript by a few copying slips, such as one changed word.
FUZZY_QUOTE_LENGTH = 40
FUZZY_QUOTE_SIMILARITY = 0.9
# A memory that repeats this many consecutive words of the quoted message copies the narration.
COPIED_WORDS = 12
# Models shorten a quote by joining passages of the message with an ellipsis, sometimes in brackets.
ELLIPSIS = re.compile(r"[\[(]?(?:\.{3}|…)[\])]?")
QUOTE_MARKS = str.maketrans({"«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})
ROLE_LABELS = {"user": "player", "assistant": "narrator"}


def message_label(message: Message, labels: dict[str, str] = ROLE_LABELS, authors: dict[str, str] | None = None) -> str:
    """Who wrote a message: the NPC who played the turn in a scene in turns, otherwise the label of its role."""
    if authors and message.author:
        return authors.get(message.author, message.author)
    return labels.get(message.role, message.role)


def transcript_items(
    session: Session, start: int, end: int, labels: dict[str, str] = ROLE_LABELS, authors: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """The story messages from start to end, numbered from 1, as the models receive them.

    In a scene in turns, authors gives the name of each NPC, which labels its turns.
    """
    return [
        {"message_number": index + 1, "role": message_label(message, labels, authors), "content": message.content}
        for index, message in enumerate(session.messages[start:end], start=start)
        if message.in_story
    ]


def narrator_message_numbers(session: Session, start: int, end: int) -> list[int]:
    return [index + 1 for index in range(start, end) if session.messages[index].narrated]


def comparable(text: str) -> tuple[str, list[int]]:
    """Reduce text to words and punctuation, ignoring Markdown emphasis, double quotes, case and spacing.

    Also return, for each character of the result, its position in the original text.
    """
    chars: list[str] = []
    positions: list[int] = []
    for position, original in enumerate(text):
        for char in normalize("NFKC", original).translate(QUOTE_MARKS).casefold():
            if char in '*_"' or char.isspace():
                char = " "
                if not chars or chars[-1] == " ":
                    continue
            chars.append(char)
            positions.append(position)
    if chars and chars[-1] == " ":
        chars.pop()
        positions.pop()
    return "".join(chars), positions


def locate_quote(quote: str, content: str) -> str | None:
    """Return the passage of content that the quote reproduces, or None when it does not appear.

    A long quote may also match a passage that is nearly identical, and the passage of the transcript is returned.
    A quote that joins passages of the message with an ellipsis matches when each passage appears, in order: the
    passage returned runs from the first to the last.
    """
    text, positions = comparable(content)
    span = find_passage(trimmed(quote), text) or find_passages(quote, text)
    if span is None:
        return None
    found, end = span
    return content[positions[found]:positions[end - 1] + 1]


def trimmed(quote: str) -> str:
    return re.sub(r"^\W+|\W+$", "", comparable(quote)[0])


def find_passage(core: str, text: str, start: int = 0, min_length: int = 8) -> tuple[int, int] | None:
    """Where core appears in text from start, exactly or, when long, nearly: its start and end."""
    if len(core) < min_length:
        return None
    found = text.find(core, start)
    length = len(core)
    if found < 0 and length >= FUZZY_QUOTE_LENGTH:
        block = SequenceMatcher(None, core, text, autojunk=False).find_longest_match(0, length, start, len(text))
        found = max(start, block.b - block.a)
        length = min(length, len(text) - found)
        if SequenceMatcher(None, core, text[found:found + length], autojunk=False).ratio() < FUZZY_QUOTE_SIMILARITY:
            found = -1
    return None if found < 0 else (found, found + length)


def find_passages(quote: str, text: str) -> tuple[int, int] | None:
    """Where the passages a quote joins with an ellipsis appear in text, each after the previous one."""
    pieces = [piece for piece in map(trimmed, ELLIPSIS.split(quote)) if piece]
    if len(pieces) < 2:
        return None
    spans: list[tuple[int, int]] = []
    for piece in pieces:
        span = find_passage(piece, text, spans[-1][1] if spans else 0, min_length=1)
        if span is None:
            return None
        spans.append(span)
    return spans[0][0], spans[-1][1]


def find_quote(session: Session, number: int, quote: str, start: int, end: int) -> tuple[int, str] | None:
    """The index of the narrator message that a quote reproduces, with the passage found there.

    The indicated message comes first; the other new narrator messages follow, because the model sometimes
    gives the number of a nearby one.
    """
    first = number - 1
    others = [index for index in range(start, end) if index != first and session.messages[index].narrated]
    for index in [first, *others]:
        passage = locate_quote(quote, session.messages[index].content)
        if passage is not None:
            return index, passage
    return None


def copies_words(text: str, passage: str) -> bool:
    """Whether the text repeats COPIED_WORDS or more consecutive words of the passage."""
    words = re.findall(r"\w+", text.casefold())
    quoted = " ".join(re.findall(r"\w+", passage.casefold()))
    runs = (" ".join(words[first:first + COPIED_WORDS]) for first in range(len(words) - COPIED_WORDS + 1))
    return any(f" {run} " in f" {quoted} " for run in runs)


def story_message_numbers(session: Session, start: int, end: int) -> list[int]:
    return [index + 1 for index in range(start, end) if session.messages[index].in_story]


def scene_markdown(project: Project, session: Session, language: str) -> str:
    """The scene as a transcript to read: location, date and characters, then the turns told, each with its speaker."""
    authors = project.scene_authors(session)
    narrator = translate(language, "stage.narrator")
    played = authors.get(session.played) if session.played not in (None, NARRATOR_SEAT) else None
    player = played or translate(language, "scene.export_player")
    blocks = [f"# {project.scene_location_name(session)}"]
    details = [story_date_text(language, session.date)] if session.date else []
    if authors:
        details.append(", ".join(authors.values()))
    if details:
        blocks.append(" · ".join(details))
    for message in session.messages:
        if not message.in_story:
            continue
        if message.author:
            speaker = authors.get(message.author, message.author)
        else:
            speaker = narrator if message.role == "assistant" else player
        blocks.append(f"**{speaker}**\n\n{message.content.strip()}")
    return "\n\n".join(blocks) + "\n"
