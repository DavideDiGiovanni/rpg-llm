"""The narrator's reply to a turn, streamed as it is written, and the rules for redoing the last turn."""

import json
from collections.abc import Callable, Iterator

from app.memories import read_archive
from app.provider import ChatResult, ProviderError
from app.storage import Message, Project, Session
from app.world import read_world


def last_turn_lock(project: Project, session: Session) -> str | None:
    """Why the last turn cannot be regenerated or edited, or None when it can."""
    messages = session.messages
    if session.closed:
        return "La scena è chiusa."
    if len(messages) < 2 or (messages[-2].role, messages[-1].role) != ("user", "assistant"):
        return "L'ultimo messaggio non è una risposta del narratore a un tuo turno."
    reply = len(messages) - 1
    compacted = session.compaction.compacted_messages if session.compaction else 0
    if compacted > reply - 1:
        return "L'ultimo turno è già stato riassunto dalla compattazione."
    if read_archive(project, session).analyzed.get(session.id, 0) > reply:
        return "Le memorie hanno già analizzato l'ultimo turno."
    if read_world(project, session).analyzed.get(session.id, 0) > reply:
        return "Lo stato del mondo ha già analizzato l'ultimo turno."
    return None


def add_variant(reply: Message, text: str) -> None:
    """Keep every version of the last reply and show the new one."""
    reply.variants = [*(reply.variants or [reply.content]), text]
    reply.content = text


def event(**fields: object) -> str:
    return json.dumps(fields, ensure_ascii=False) + "\n"


def reply_events(
    pieces: Iterator[str | ChatResult], stopped: Callable[[], bool], finish: Callable[[str, int | None], Session],
) -> Iterator[str]:
    """Send each piece of the reply as a line of JSON, then the saved scene or the error.

    When the player stops the reply, the text written so far becomes the reply.
    """
    written: list[str] = []
    result: ChatResult | None = None
    try:
        for piece in pieces:
            if isinstance(piece, ChatResult):
                result = piece
            else:
                written.append(piece)
                yield event(text=piece)
            if stopped():
                break
        text = result.content if result else "".join(written).strip()
        if not text:
            raise ProviderError("Il narratore non ha scritto nulla.")
        session = finish(text, result.prompt_tokens if result else None)
        yield event(session=session.model_dump(mode="json"))
    except ProviderError as error:
        yield event(error=str(error))
    finally:
        close = getattr(pieces, "close", None)
        if callable(close):
            close()
