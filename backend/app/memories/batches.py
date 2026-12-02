from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.memories.models import MemoryEntry


MemoryLog = Callable[[dict[str, Any]], None]
RECENT_MEMORY_LIMIT = 8
MEMORY_CARRY_MESSAGES = 8


@dataclass(frozen=True)
class BatchResult:
    end: int
    additions: list[MemoryEntry]
    rejected: int
