from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from app.core.storage import Project
from app.i18n import AppError
from app.llm.provider import ChatMessage, ChatProvider, GameProfile
from app.llm.structured import ask_structured, json_request


class Repetition(BaseModel):
    """A new proposal that repeats an earlier item, by their numbers in the list sent to the model."""

    model_config = ConfigDict(extra="forbid")

    new: Annotated[int, Field(strict=True, gt=0)]
    earlier: Annotated[int, Field(strict=True, gt=0)]


UNIFY_LIMIT = 40


@dataclass(frozen=True)
class Unification[T, M]:
    """The items numbered for the model, from 1, with the first new one, and the repetitions it found."""

    items: list[T]
    first_new: int
    reply: M
    record: dict[str, Any]


def ask_repetitions[T, M: BaseModel](
    project: Project, provider_factory: Callable[[GameProfile], ChatProvider], profile: GameProfile,
    collection: list[T], new_ids: set[str],
    instructions: str, subject: dict[str, str], schema: dict, model: type[M], record: dict[str, Any],
    *, describe: Callable[[T], dict[str, Any]] | None = None, collecting: bool = False,
) -> Unification[T, M] | None:
    """Ask which new pending items repeat an earlier one, pending or approved, among the most recent.

    Return None when there is nothing to compare or the model fails: the items then stay as they are.
    """
    earlier = [item for item in collection if item.id not in new_ids and item.status in ("pending", "approved")]
    new = [item for item in collection if item.id in new_ids and item.status == "pending"]
    items = earlier[-UNIFY_LIMIT:] + new
    if not new or len(items) < 2:
        return None
    first_new = len(items) - len(new) + 1
    descriptions = [describe(item) if describe else {"text": item.text} for item in items]
    messages = unification_messages(instructions, subject, descriptions, first_new)
    try:
        reply, record = ask_structured(
            project, provider_factory, profile, messages, schema, model, record, collecting=collecting,
        )
    except AppError:
        return None
    return Unification(items, first_new, reply, record)


def unification_messages(
    instructions: str, subject: dict[str, str], items: list[dict[str, Any]], first_new: int,
) -> list[ChatMessage]:
    sources = {
        **subject,
        "first_new": first_new,
        "items": [{"number": number, **item} for number, item in enumerate(items, start=1)],
    }
    return json_request(instructions, sources)


def check_repetitions(repetitions: list[Repetition], count: int, first_new: int) -> list[str | None]:
    """The reason to reject each repetition, or None when its numbers can be applied."""
    used: set[int] = set()
    reasons: list[str | None] = []
    for repetition in repetitions:
        numbers = {repetition.new, repetition.earlier}
        if not first_new <= repetition.new <= count or repetition.earlier >= repetition.new:
            reasons.append("Invalid numbers.")
        elif used & numbers:
            reasons.append("Item already used in another repetition.")
        else:
            used |= numbers
            reasons.append(None)
    return reasons
