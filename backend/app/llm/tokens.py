import re
from collections.abc import Callable
from math import ceil

from app.llm.provider import ChatMessage


TOKEN_PART = re.compile(r"\w+|[^\w\s]")


def text_tokens(text: str) -> int:
    # An approximate UTF-8 budget, with a floor for punctuation and short words.
    return max(ceil(len(text.encode("utf-8")) / 3.4), sum(1 for _ in TOKEN_PART.finditer(text)))


def estimate_tokens(messages: list[ChatMessage]) -> int:
    return 8 + sum(7 + text_tokens(message["content"]) for message in messages)


def fill_budget[T](candidates: list[T], render: Callable[[list[T]], str], budget: int) -> list[T]:
    """The candidates, taken in order of priority, that still fit the budget once rendered together."""
    chosen: list[T] = []
    for candidate in candidates:
        if estimate_tokens([{"role": "system", "content": render([*chosen, candidate])}]) <= budget:
            chosen.append(candidate)
    return chosen
