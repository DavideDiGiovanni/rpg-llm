import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from app.core.storage import Project
from app.i18n import AppError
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
UNREADABLE_ANALYSIS = "error.memory_profile.unreadable"
logger = logging.getLogger(__name__)


def json_request(instructions: str, sources: dict[str, Any]) -> list[ChatMessage]:
    """The system instructions and a user message with the sources as JSON."""
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps(sources, ensure_ascii=False)},
    ]


def generate_with_output_retry(
    profile: GameProfile, provider_factory: Callable[[GameProfile], ChatProvider],
    messages: list[ChatMessage], *, schema: dict | None = None,
) -> ChatResult:
    """Retry truncated Memory replies with the original prompt and a larger request-local output limit."""
    options = profile.options
    output_limit = options.num_predict
    prompt_tokens = estimate_tokens(messages)
    for attempt in range(OUTPUT_RETRIES + 1):
        provider = provider_factory(profile)
        result = generate_chat(provider, messages) if schema is None else generate_structured_chat(provider, messages, schema)
        if result.done_reason != "length" or attempt == OUTPUT_RETRIES or profile.provider == "chatgpt":
            break
        prompt_tokens = max(prompt_tokens, result.prompt_tokens or 0)
        next_limit = min(output_limit * 2, options.num_ctx - prompt_tokens)
        if next_limit <= output_limit:
            break
        logger.info("Retrying a truncated Memory reply with %d output tokens (was %d)", next_limit, output_limit)
        output_limit = next_limit
        profile = profile.model_copy(update={"options": options.model_copy(update={"num_predict": output_limit})})
    return result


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


def ask_structured[M: BaseModel](
    project: Project, provider_factory: Callable[[GameProfile], ChatProvider], profile: GameProfile,
    messages: list[ChatMessage], schema: dict,
    model: type[M], record: dict[str, Any], *, context_too_small: str = "error.memory_profile.context_too_small",
    truncated: str = "error.memory_profile.truncated", retry_truncated: bool = True, collecting: bool = False,
) -> tuple[M, dict[str, Any]]:
    """Ask the model for JSON matching the schema and read it as model.

    Return the reply and its log record, which the caller completes with the outcome of each proposal and writes
    with record_analysis. A failure is written before it is raised, to the training data too while collecting.
    """
    if estimate_tokens(messages) > profile.options.num_ctx - profile.options.num_predict:
        raise AppError(context_too_small, status_code=422)
    record = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"), "model": profile.model, **record,
        "prompt": messages, "schema": schema,
    }

    def failure(error: ProviderError) -> ProviderError:
        record_analysis(project, {**record, "error": str(error)}, collecting=collecting)
        return error

    try:
        result = (
            generate_with_output_retry(profile, provider_factory, messages, schema=schema) if retry_truncated
            else generate_structured_chat(provider_factory(profile), messages, schema)
        )
    except ProviderError as error:
        raise failure(error)
    record |= {"done_reason": result.done_reason, "response": result.content}
    try:
        reply = parse_reply(result, model, truncated=truncated)
    except ProviderError as error:
        raise failure(error)
    return reply, record
