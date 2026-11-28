"""The narrator's reply to a turn, streamed as it is written, and the rules for redoing the last turn."""

import json
from collections.abc import Callable, Iterator

from app.memories import read_archive
from app.provider import ChatResult, ProviderError
from app.storage import Message, Project, Session
from app.world import read_world


def last_turn_lock(project: Project, session: Session) -> str | None:
    """The message key of why the last turn cannot be regenerated or edited, or None when it can."""
    messages = session.messages
    if session.closed:
        return "error.scene.closed"
    if len(messages) < 2 or (messages[-2].role, messages[-1].role) != ("user", "assistant"):
        return "error.turn.not_a_reply"
    reply = len(messages) - 1
    compacted = session.compaction.compacted_messages if session.compaction else 0
    if compacted > reply - 1:
        return "error.turn.compacted"
    if read_archive(project, session).analyzed.get(session.id, 0) > reply:
        return "error.turn.memories_analyzed"
    if read_world(project, session).analyzed.get(session.id, 0) > reply:
        return "error.turn.world_analyzed"
    return None


def add_variant(reply: Message, text: str) -> None:
    """Keep every version of the last reply and show the new one."""
    reply.variants = [*(reply.variants or [reply.content]), text]
    reply.content = text


def event(**fields: object) -> str:
    return json.dumps(fields, ensure_ascii=False) + "\n"


def reply_events(
    pieces: Iterator[str | ChatResult], stopped: Callable[[], bool], finish: Callable[[str, int | None], Session],
    language: str,
) -> Iterator[str]:
    """Send each piece of the reply as a line of JSON, then the saved scene or the error in the interface language.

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
            raise ProviderError("error.reply.empty")
        session = finish(text, result.prompt_tokens if result else None)
        yield event(session=session.model_dump(mode="json"))
    except ProviderError as error:
        yield event(error=error.message(language))
    finally:
        close = getattr(pieces, "close", None)
        if callable(close):
            close()
