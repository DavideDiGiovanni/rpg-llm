"""The narrator's reply to a turn, streamed as it is written, and the rules for redoing the last turn."""

import json
import logging
from collections.abc import Callable, Iterator

from app.core.models import NARRATOR_SEAT, Message, Session, Slug
from app.core.storage import Project
from app.llm.provider import ChatResult, ProviderError
from app.memories.archive import read_memories
from app.world.state import read_world


logger = logging.getLogger(__name__)


def last_turn_lock(project: Project, session: Session) -> str | None:
    """The message key of why the last turn cannot be regenerated or edited, or None when it can.

    The opening written by whoever plays the narrator can be edited too.
    """
    messages = session.messages
    if session.closed:
        return "error.scene.closed"
    reply = len(messages) - 1
    if reply == 0 and messages[0].written:
        start = 0
    elif len(messages) < 2 or (messages[-2].role, messages[-1].role) != ("user", "assistant"):
        return "error.turn.not_a_reply"
    else:
        start = reply - 1
    compacted = session.compaction.compacted_messages if session.compaction else 0
    if compacted > start:
        return "error.turn.compacted"
    if any(read_memories(project, session, character).analyzed_messages > reply for character in session.characters):
        return "error.turn.memories_analyzed"
    if read_world(project, session).analyzed.get(session.id, 0) > reply:
        return "error.turn.world_analyzed"
    return None


def deletion_start(session: Session) -> int:
    """The first message that deleting the last one removes with it.

    A hidden request or an out-of-game question goes with its reply.
    """
    last = len(session.messages) - 1
    before = session.messages[last - 1] if last > 0 else None
    if session.messages[last].role == "assistant" and before is not None and before.role == "user" and (
        before.opening_pass or before.out_of_game
    ):
        return last - 1
    return last


def deletion_lock(project: Project, session: Session) -> str | None:
    """The message key of why the last message cannot be deleted, or None when it can."""
    if session.closed:
        return "error.scene.closed"
    if not session.messages:
        return "error.delete.opening"
    start = deletion_start(session)
    removed = session.messages[start:]
    # Only the opening written by whoever plays the narrator can be deleted, emptying the scene.
    if start == 0 and not (len(session.messages) == 1 and session.messages[0].written):
        return "error.delete.opening"
    if any(message.story_date is not None for message in removed):
        return "error.delete.time_marker"
    # An exit and the first entrance of an NPC can be taken back; the return of an NPC who had left cannot.
    if any(read_memories(project, session, character).analyzed_messages > 0
           for character in entering_characters(session, start)):
        return "error.delete.cast_change"
    compacted = session.compaction.compacted_messages if session.compaction else 0
    if compacted > start:
        return "error.turn.compacted"
    if any(read_memories(project, session, character).analyzed_messages > start for character in session.characters):
        return "error.turn.memories_analyzed"
    if read_world(project, session).analyzed.get(session.id, 0) > start:
        return "error.turn.world_analyzed"
    return None


def entering_characters(session: Session, start: int) -> list[Slug]:
    """The characters whose presence in the scene starts from the message at start on; those present from the
    opening stay when it is deleted."""
    return [character for character, begin in session.character_starts.items() if begin >= start and begin > 0]


def delete_last(session: Session) -> None:
    """Remove the last message with what goes with it: the NPCs who entered with it, and the exits it records.

    In a scene in turns, deleting a turn gives the turn back to its author; an entrance or an out-of-game exchange
    leaves the turn where it is.
    """
    start = deletion_start(session)
    removed = session.messages[start:]
    for character in entering_characters(session, start):
        # The character played, who entered with their own message, keeps their seat to enter again.
        session.drop_character(character, keep_seat=character == session.played)
    for character, end in list(session.character_exits.items()):
        if end > start:
            session.cancel_exit(character)
    del session.messages[start:]
    if session.messages and session.messages[-1].role == "user":
        # A player's turn that brought NPCs in waits again for its reply, without them.
        session.messages[-1].character_intros = []
    first = removed[0]
    if session.turn_order is None or first.out_of_game or (first.opening_pass and not first.turn_request):
        return
    reply = removed[-1]
    seat = reply.author or NARRATOR_SEAT
    if seat in session.turn_order:
        session.turn_index = session.turn_order.index(seat)


def add_variant(reply: Message, text: str, direction: str = "", passed: bool = False) -> None:
    """Keep every version of the last reply, each with the direction that produced it, and show the new one.

    On an NPC turn, each version also records whether the NPC passed.
    """
    versions = reply.variants or [reply.content]
    directions = reply.variant_directions or [""] * len(versions)
    if reply.author:
        passes = reply.variant_passes or [reply.passed] * len(versions)
        reply.variant_passes = [*passes, passed]
        reply.passed = passed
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
        # The stream has already answered 200, so the server log would not show the failure otherwise.
        logger.warning("The reply ended with an error. %s", error.message("en"))
        yield event(error=error.message(language))
    finally:
        close = getattr(pieces, "close", None)
        if callable(close):
            close()
