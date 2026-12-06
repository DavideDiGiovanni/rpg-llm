"""How a character is now, on the campaign's copy of its card, and the history of the card's changes.

The campaign's card is who the character is now: the app rewrites its «Now» fields at the end of each scene and the
player edits it in the Campaign window. Every change keeps the card as it was before, so the latest one can be undone.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self
from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.core.cards import CARD_LOCK, NPC_KEYS, Card, body_field, parse_card, render_card, split_card
from app.core.models import CardSource, Slug
from app.core.storage import Project, write_atomically
from app.core.story_time import StoryDate
from app.i18n import AppError, Language, translate
from app.llm.provider import Settings
from app.memories.archive import ARCHIVE_LOCK, read_archive, save_archive
from app.memories.models import CardChange, MemoryArchive, ProfileSection
from app.training.collection import append_review


# The changes kept for each character, oldest dropped first.
HISTORY_LIMIT = 20
# The «Now» fields of a card, in the order the prompts read them.
NOW_FIELDS = ("pending", "goals", "commitments", "mood", "condition", "tensions")
# The most items each list keeps; the model is not told, since a cap in the schema reads as a target.
NOW_LIMITS = {"pending": 5, "goals": 3, "commitments": 6, "tensions": 3}
BODY = "body"

NowLine = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


class ClosedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item: NowLine
    outcome: Literal["done", "failed", "dropped"]


class NowUpdate(BaseModel):
    """The model's «Now» of a character, rewritten whole."""

    model_config = ConfigDict(extra="forbid")

    pending: list[NowLine]
    goals: list[NowLine]
    commitments: list[NowLine]
    mood: NowLine
    condition: NowLine
    tensions: list[NowLine]
    closed: list[ClosedItem]

    @model_validator(mode="after")
    def keep_limits(self) -> Self:
        for key, limit in NOW_LIMITS.items():
            items = [item for item in getattr(self, key) if item]
            # The first items are the most pressing.
            setattr(self, key, items[:limit])
        return self

    def fields(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in NOW_FIELDS}


def now_fields(card_text: str) -> dict[str, Any]:
    data = parse_card(card_text, "card.md").data
    return {key: getattr(data, key) for key in NOW_FIELDS}


def review_now(project: Project, character: Slug, change: CardChange, decision: str, **details: Any) -> None:
    """While collecting training data, write the tester's verdict on the model's rewrite of «Now»: undone, or
    corrected by hand with the fields as the tester left them."""
    if Settings.read(project.settings_path).memory_data_collection:
        append_review(
            project, session=change.session, character=character, entry_id=change.id, by="tester", decision=decision,
            task="now", **details,
        )


def latest_now_change(archive: MemoryArchive) -> CardChange | None:
    """The model's latest change of the card that wrote some «Now» fields."""
    return next((
        change for change in reversed(archive.card_history)
        if change.origin == "model" and set(change.fields) & set(NOW_FIELDS)
    ), None)


def closed_text(item: ClosedItem, language: Language) -> str:
    """A goal, commitment or pending request taken off the card, with what became of it."""
    return f"{item.item} ({translate(language, f'card_history.{item.outcome}')})"


class CardChangeView(BaseModel):
    id: Slug
    created_at: datetime
    origin: Literal["model", "manual"]
    fields: list[str]
    story_date: StoryDate | None
    closed: list[str]
    # Only the latest change can be undone.
    undoable: bool


def record_change(
    archive: MemoryArchive, before: str, after: str, origin: Literal["model", "manual"], *,
    session: Slug | None = None, story_date: StoryDate | None = None, memories: Iterable[Slug] = (),
    closed: Iterable[str] = (),
) -> CardChange | None:
    """Add the change from before to after to the archive's history; None when the card did not change."""
    old, new = parse_card(before, "card.md"), parse_card(after, "card.md")
    fields = [key for key in new.data.model_dump() if getattr(old.data, key, None) != getattr(new.data, key, None)]
    if old.body.strip() != new.body.strip():
        fields.append(BODY)
    if not fields:
        return None
    change = CardChange(
        id=uuid4().hex, created_at=datetime.now(UTC), origin=origin, fields=fields, session=session,
        story_date=story_date, memories=list(memories), closed=list(closed), before=before,
    )
    archive.card_history = [*archive.card_history, change][-HISTORY_LIMIT:]
    return change


def update_card_data(
    project: Project, cards: CardSource, character: Slug, archive: MemoryArchive, update: dict[str, Any], *,
    session: Slug | None, story_date: StoryDate | None, memories: Iterable[Slug] = (), closed: Iterable[str] = (),
) -> CardChange | None:
    """Write the model's change of some front matter keys on the campaign's card, recording it in the archive.

    The rest of the card stays as it is; the caller saves the archive.
    """
    with CARD_LOCK:
        path = project.card_path(cards, character)
        before = path.read_text(encoding="utf-8")
        card = parse_card(before, path.name)
        after = render_card(Card(data=card.data.model_copy(update=update), body=card.body), NPC_KEYS)
        change = record_change(
            archive, before, after, "model", session=session, story_date=story_date, memories=memories, closed=closed,
        )
        if change is not None:
            write_atomically(project.root, path, after.encode())
        return change


def card_section(card: Card, section: ProfileSection) -> str:
    """The text of a section of the card a slow proposal rewrites: a front matter key, or a body section."""
    if section in ("ambition", "fears"):
        return getattr(card.data, section)
    _title, _intro, sections = split_card(card.body)
    return "\n\n".join(text for heading, text in sections if body_field(heading) == section)


def with_card_section(card: Card, section: ProfileSection, text: str, language: Language) -> Card:
    """The card with a section rewritten; a body section missing from the card is added after the ones before it."""
    if section in ("ambition", "fears"):
        return Card(data=card.data.model_copy(update={section: text}), body=card.body)
    title, intro, sections = split_card(card.body)
    heading = next((heading for heading, _text in sections if body_field(heading) == section), None)
    kept = [(heading_, text_) for heading_, text_ in sections if body_field(heading_) != section]
    # Appearance comes first, personality after it.
    at = 0 if section == "appearance" else sum(body_field(heading_) == "appearance" for heading_, _text in kept)
    kept.insert(at, (heading or translate(language, f"card.{section}"), text))
    blocks = [f"# {title}", intro, *(f"## {heading_}\n\n{text_}" for heading_, text_ in kept)]
    return Card(data=card.data, body="\n\n".join(block for block in blocks if block))


def change_card_section(
    project: Project, cards: CardSource, character: Slug, archive: MemoryArchive, section: ProfileSection,
    text: str, language: Language, *, memories: Iterable[Slug] = (),
) -> CardChange | None:
    """Write an approved slow proposal on the campaign's card, recording the change in the archive."""
    with CARD_LOCK:
        path = project.card_path(cards, character)
        before = path.read_text(encoding="utf-8")
        card = with_card_section(parse_card(before, path.name), section, text, language)
        after = render_card(card, NPC_KEYS)
        change = record_change(archive, before, after, "model", memories=memories)
        if change is not None:
            write_atomically(project.root, path, after.encode())
        return change


def undo_change(project: Project, cards: CardSource, character: Slug, archive: MemoryArchive, change_id: Slug) -> None:
    """Put back the card as it was before the latest change; the caller saves the archive."""
    if not archive.card_history or archive.card_history[-1].id != change_id:
        raise AppError("error.card_history.not_latest", status_code=409)
    change = archive.card_history.pop()
    if change.origin == "model" and set(change.fields) & set(NOW_FIELDS):
        review_now(project, character, change, "dismissed")
    with CARD_LOCK:
        write_atomically(project.root, project.card_path(cards, character), change.before.encode())
    if archive.profile_run is not None and archive.profile_run.change == change.id:
        archive.profile_run.change = None


def history_view(archive: MemoryArchive) -> list[CardChangeView]:
    """The card's changes, the most recent first."""
    latest = archive.card_history[-1].id if archive.card_history else None
    return [
        CardChangeView(
            id=change.id, created_at=change.created_at, origin=change.origin, fields=change.fields,
            story_date=change.story_date, closed=change.closed, undoable=change.id == latest,
        )
        for change in reversed(archive.card_history)
    ]


def card_history_router(project: Project) -> APIRouter:
    router = APIRouter(prefix="/api/campaigns/{campaign_id}/characters/{character}/card-history")

    def campaign_cards(campaign_id: Slug, character: Slug) -> CardSource:
        cards = project.campaign(campaign_id).cards
        if not project.card_path(cards, character).is_file():
            raise AppError("error.portrait.owner_not_found", status_code=404)
        return cards

    @router.get("")
    def card_history(campaign_id: Slug, character: Slug) -> list[CardChangeView]:
        with ARCHIVE_LOCK:
            return history_view(read_archive(project, campaign_cards(campaign_id, character), character))

    @router.post("/{change_id}/undo")
    def undo(campaign_id: Slug, character: Slug, change_id: Slug) -> list[CardChangeView]:
        with ARCHIVE_LOCK:
            cards = campaign_cards(campaign_id, character)
            archive = read_archive(project, cards, character)
            undo_change(project, cards, character, archive, change_id)
            save_archive(project, cards, character, archive)
            return history_view(archive)

    return router

