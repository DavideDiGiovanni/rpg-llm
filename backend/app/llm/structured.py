import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from time import monotonic
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.prompts import prompt_text
from app.core.storage import Project
from app.i18n import AppError, Language
from app.llm.memory_log import record_analysis
from app.llm.provider import (
    ChatMessage,
    ChatProvider,
    ChatResult,
    GameProfile,
    ProviderError,
    generate_chat,
    generate_structured_chat,
)
from app.llm.tokens import estimate_tokens


OUTPUT_RETRIES = 2
# JSON replies start with at least this output limit: the Reply limit of the profiles is sized for narration, and
# off-screen actions, world analyses and reorganizations often need more.
STRUCTURED_OUTPUT_LIMIT = 4096
UNREADABLE_ANALYSIS = "error.memory_profile.unreadable"
logger = logging.getLogger(__name__)


def json_request(instructions: str, sources: dict[str, Any]) -> list[ChatMessage]:
    """The system instructions and a user message with the sources as JSON."""
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]


def with_output_limit(profile: GameProfile, limit: int) -> GameProfile:
    return profile.model_copy(update={"options": profile.options.model_copy(update={"num_predict": limit})})


def generate_with_output_retry(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider],
    messages: list[ChatMessage], *, schema: dict | None = None,
) -> ChatResult:
    """Retry truncated replies with the original prompt and a larger request-local output limit.

    A JSON reply, with a schema, starts from STRUCTURED_OUTPUT_LIMIT, as far as the context leaves room for it.
    """
    options = profile.options
    output_limit = options.num_predict
    prompt_tokens = estimate_tokens(messages)
    if schema is not None:
        output_limit = max(output_limit, min(STRUCTURED_OUTPUT_LIMIT, options.num_ctx - prompt_tokens))
        profile = with_output_limit(profile, output_limit)
    usage: dict[str, int | float] = {}
    for attempt in range(OUTPUT_RETRIES + 1):
        provider = provider_factory(profile)
        result = generate_chat(provider, messages) if schema is None else generate_structured_chat(provider, messages, schema)
        usage = added_usage(usage, result.usage)
        if result.done_reason != "length" or attempt == OUTPUT_RETRIES or profile.provider == "chatgpt":
            break
        prompt_tokens = max(prompt_tokens, result.prompt_tokens or 0)
        next_limit = min(output_limit * 2, options.num_ctx - prompt_tokens)
        if next_limit <= output_limit:
            break
        logger.info("Retrying a truncated reply with %d output tokens (was %d)", next_limit, output_limit)
        output_limit = next_limit
        profile = with_output_limit(profile, output_limit)
    return replace(result, usage=usage)


def added_usage(total: dict[str, int | float], usage: dict[str, int | float]) -> dict[str, int | float]:
    """The counts and timings of two calls together, as in the log of a request that took both."""
    return {name: round(total.get(name, 0) + usage.get(name, 0), 2) for name in {**total, **usage}}


def parse_reply[M: BaseModel](
    result: ChatResult, model: type[M], *, truncated: str = "error.memory_profile.truncated",
) -> M:
    """Read a structured reply, raising ProviderError when it was cut short or does not match the model."""
    if result.done_reason == "length":
        raise ProviderError(truncated)
    try:
        return model.model_validate_json(result.content)
    except ValidationError as error:
        raise ProviderError(UNREADABLE_ANALYSIS) from error


def parse_items[M: BaseModel](
    result: ChatResult, item_model: type[M], field: str, *, truncated: str = "error.memory_profile.truncated",
    prepare: Callable[[Any], Any] = lambda item: item,
) -> tuple[list[M], list[dict[str, Any]]]:
    """Read the list in a structured reply item by item: an invalid item is dropped and reported, the others kept.

    prepare may mend an item before it is validated. The reply is unreadable only when it was cut short, is not JSON
    or has no list in field.
    """
    if result.done_reason == "length":
        raise ProviderError(truncated)
    try:
        data = json.loads(result.content)
    except json.JSONDecodeError as error:
        raise ProviderError(UNREADABLE_ANALYSIS) from error
    items = data.get(field) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ProviderError(UNREADABLE_ANALYSIS)
    kept: list[M] = []
    dropped: list[dict[str, Any]] = []
    for number, item in enumerate(items, start=1):
        try:
            kept.append(item_model.model_validate(prepare(item)))
        except ValidationError as error:
            problems = error.errors(include_url=False, include_input=False)
            dropped.append({"item": number, "errors": [{"field": problem["loc"], "message": problem["msg"]}
                                                       for problem in problems]})
    return kept, dropped


def elapsed(started: float, until: float | None = None) -> float:
    """The seconds from started to until, or to now."""
    return round((monotonic() if until is None else until) - started, 1)


def ask_structured[M: BaseModel](
    project: Project, provider_factory: Callable[[GameProfile], ChatProvider], profile: GameProfile,
    messages: list[ChatMessage], schema: dict,
    model: type[M], record: dict[str, Any], *, context_too_small: str = "error.memory_profile.context_too_small",
    truncated: str = "error.memory_profile.truncated",
    shorten_language: Language | None = None, collecting: bool = False,
) -> tuple[M, dict[str, Any]]:
    """Ask the model for JSON matching the schema and read it as model.

    Return the reply and its log record, which the caller completes with the outcome of each proposal and writes
    with record_analysis. A failure is written before it is raised, to the training data too while collecting.
    With shorten_language, a reply whose only fault is overlong texts is asked once to shorten them.
    """
    prompt_budget = profile.options.num_ctx - profile.options.num_predict
    if estimate_tokens(messages) > prompt_budget:
        raise AppError(context_too_small, status_code=422)
    record = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"), "model": profile.model, **record,
        "prompt": messages, "schema": schema,
    }

    started = monotonic()
    usage: dict[str, int | float] = {}
    repairing = False
    while True:
        record = {**record, "prompt": messages}
        try:
            result = generate_with_output_retry(profile, provider_factory, messages, schema=schema)
        except ProviderError as error:
            record_analysis(project, {**record, "error": str(error), "seconds": elapsed(started), "usage": usage},
                            collecting=collecting)
            raise

        usage = added_usage(usage, result.usage)
        result_record = {
            **record, "done_reason": result.done_reason, "response": result.content, "seconds": elapsed(started),
            "usage": usage,
        }
        try:
            return parse_reply(result, model, truncated=truncated), result_record
        except ProviderError as error:
            validation = error.__cause__
            problems = (
                validation.errors(include_url=False, include_input=False)
                if isinstance(validation, ValidationError) else []
            )
            diagnostics = [
                {"field": problem["loc"], "message": problem["msg"]} for problem in problems
            ]
            record_analysis(
                project, {**result_record, "error": str(error), "validation_errors": diagnostics},
                collecting=collecting,
            )
            if repairing or shorten_language is None or not problems or not all(
                problem["type"] == "string_too_long" and problem["loc"][-1:] == ("text",)
                for problem in problems
            ):
                raise

            limits = "\n".join(
                prompt_text(
                    "shorten.limit", shorten_language, field=".".join(map(str, problem["loc"])),
                    limit=problem["ctx"]["max_length"],
                )
                for problem in problems
            )
            messages = [
                *messages,
                {"role": "assistant", "content": result.content},
                {"role": "user", "content": prompt_text("shorten.request", shorten_language, limits=limits)},
            ]
            if estimate_tokens(messages) > prompt_budget:
                raise
            repairing = True
