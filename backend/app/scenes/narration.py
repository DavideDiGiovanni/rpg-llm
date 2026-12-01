"""The narrator's reply to a turn, streamed as it is written, and the rules for redoing the last turn."""

import json
from collections.abc import Callable, Iterator

from app.core.models import Message, Session
from app.core.storage import Project
from app.llm.provider import ChatResult, ProviderError
from app.memories.archive import read_memories
from app.world.state import read_world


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
    if any(read_memories(project, session, character).analyzed_messages > reply for character in session.characters):
        return "error.turn.memories_analyzed"
    if read_world(project, session).analyzed.get(session.id, 0) > reply:
        return "error.turn.world_analyzed"
    return None


def add_variant(reply: Message, text: str, direction: str = "") -> None:
    """Keep every version of the last reply, each with the direction that produced it, and show the new one."""
    versions = reply.variants or [reply.content]
    directions = reply.variant_directions or [""] * len(versions)
    reply.variants = [*versions, text]
    reply.variant_directions = [*directions, direction]
    reply.content = text


def event(**fields: object) -> str:
    return json.dumps(fields, ensure_ascii=False) + "\n"


def reply_events(
    pieces: Iterator[str | ChatResult], stopped: Callable[[], bool], finish: Callable[[str, int | None], Session],
    language: str, *, require_complete: bool = False,
) -> Iterator[str]:
    """Send each piece of the reply as a line of JSON, then the saved scene or the error in the interface language.

    Ordinary replies keep the text written so far on stop. A character entrance needs a complete reply.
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
                if require_complete:
                    return
                break
        text = result.content if result else "".join(written).strip()
        if not text:
            raise ProviderError("error.reply.empty")
        if require_complete:
            if result is None:
                raise ProviderError("error.ollama.interrupted")
            if result.done_reason == "length":
                raise ProviderError("error.game_profile.truncated")
        session = finish(text, result.prompt_tokens if result else None)
        yield event(session=session.model_dump(mode="json"))
    except ProviderError as error:
        yield event(error=error.message(language))
    finally:
        close = getattr(pieces, "close", None)
        if callable(close):
            close()
