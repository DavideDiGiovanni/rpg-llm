"""The operations in progress, in one registry, so that operations that would conflict refuse each other."""

from collections.abc import Hashable
from dataclasses import dataclass
from threading import Lock
from typing import Self

from app.i18n import AppError


@dataclass(frozen=True)
class Holding:
    campaign: str
    exclusive: bool


class Claim:
    """An operation in progress: release it when it ends, or use it as a context manager."""

    def __init__(self, claims: "Claims", key: Hashable):
        self.claims = claims
        self.key = key

    def release(self) -> None:
        self.claims.release(self.key)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.release()


class Claims:
    """Each operation holds a key within its campaign; two operations cannot hold the same key.

    An exclusive operation, such as deleting the campaign or saving a checkpoint of it, needs the whole
    campaign: it is refused while any other operation holds a key of the campaign, and while it runs
    every other operation on the campaign is refused.
    """

    def __init__(self) -> None:
        self.lock = Lock()
        self.held: dict[Hashable, Holding] = {}

    def claim(self, key: Hashable, campaign: str, busy: str, *, exclusive: bool = False) -> Claim:
        """Hold key for campaign, or raise a 409 AppError with the busy message key."""
        with self.lock:
            in_campaign = [holding for holding in self.held.values() if holding.campaign == campaign]
            if key in self.held or (exclusive and in_campaign):
                raise AppError(busy, status_code=409)
            if any(holding.exclusive for holding in in_campaign):
                raise AppError("error.campaign.busy", status_code=409)
            self.held[key] = Holding(campaign, exclusive)
        return Claim(self, key)

    def release(self, key: Hashable) -> None:
        with self.lock:
            self.held.pop(key, None)

    def holds(self, key: Hashable) -> bool:
        with self.lock:
            return key in self.held


CLAIMS = Claims()


def whole_campaign(campaign: str) -> Claim:
    """Claim the campaign for an operation that reads or changes all of it, such as a checkpoint or its deletion."""
    return CLAIMS.claim(("campaign", campaign), campaign, "error.campaign.operation_running", exclusive=True)


def campaign_change(campaign: str) -> Claim:
    """Claim the campaign for a change that other campaign changes must wait for."""
    return CLAIMS.claim(("campaign", campaign), campaign, "error.campaign.busy")
