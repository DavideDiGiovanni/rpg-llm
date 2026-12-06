import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from shutil import rmtree
from time import monotonic
from typing import Annotated, Self

from fastapi import APIRouter, status
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.campaign.checkpoints import checkpoints_dir, prune_autosaves, save_checkpoint
from app.core.models import (
    Campaign,
    CampaignChange,
    CampaignRequest,
    OpeningAction,
    PlayedSeat,
    SceneClosed,
    SceneSelection,
    Session,
    Slug,
    TimeAdvance,
    TimeSkip,
)
from app.core.storage import CAMPAIGN_FILE, Project, write_atomically
from app.core.story_time import StoryDate
from app.core.tasks import campaign_change, whole_campaign
from app.i18n import AppError
from app.llm.memory_log import append_memory_log
from app.llm.provider import ChatProvider, GameProfile, Settings
from app.llm.structured import elapsed
from app.memories.archive import ARCHIVE_LOCK, MEMORY_FILE, MEMORY_PAGE, memory_dir
from app.memories.profiles import update_after_offscreen
from app.scenes.prompting import adapt_opening
from app.world.offscreen import (
    NOTE_LIMIT,
    SETTLED_LIMIT,
    Follow,
    OffscreenAction,
    OffscreenPlan,
    action_actors,
    actor_of,
    apply_offscreen,
    involved,
)
from app.world.state import WORLD_LOCK, WORLD_STATE_FILE, WORLD_STATE_PAGE


logger = logging.getLogger(__name__)


class SceneTime(BaseModel):
    """A scene and its campaign after story time has passed."""

    session: Session
    campaign: Campaign
    next_session: Session | None = None


class CampaignTime(TimeAdvance):
    since: StoryDate | None = None


class TimeProgress(TimeSkip):
    since: StoryDate | None = None
    expected_updated_at: AwareDatetime | None = None
    actions: Annotated[list[OffscreenAction], Field(max_length=NOTE_LIMIT)] = Field(default_factory=list)
    settled: Annotated[list[Follow], Field(max_length=SETTLED_LIMIT)] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_time_passes(self) -> Self:
        if self.kind == "nessuno" and (self.actions or self.settled or self.note):
            raise ValueError("off-screen actions and a time note need some time to pass")
        return self


class EndSceneProgress(TimeProgress):
    next_scene: SceneSelection | None = None


class OffscreenSetting(BaseModel):
    enabled: bool


class PlayedChoice(BaseModel):
    played: PlayedSeat | None


def time_files(project: Project, session: Session, plan: OffscreenPlan) -> list[Path]:
    folder = project.campaign_dir(session.world, session.campaign)
    paths = [project.scene_path(session), folder / CAMPAIGN_FILE]
    if plan.actions or plan.settled:
        paths.extend(folder / filename for filename in (WORLD_STATE_FILE, WORLD_STATE_PAGE))
        for character in sorted(involved(project, session, plan)):
            memory = memory_dir(project, session.cards, character)
            paths.extend(memory / filename for filename in (MEMORY_FILE, MEMORY_PAGE))
            paths.append(project.card_path(session.cards, character))
    return paths


@contextmanager
def time_writes(project: Project, files: list[Path]) -> Iterator[list[Path]]:
    """Restore the touched files when any part of a time change fails."""
    previous: dict[Path, bytes | None] = {}
    for path in files:
        try:
            previous[path] = path.read_bytes()
        except FileNotFoundError:
            previous[path] = None
    checkpoints: list[Path] = []
    try:
        yield checkpoints
    except Exception:
        for path, original in previous.items():
            try:
                if original is None:
                    path.unlink(missing_ok=True)
                elif not path.exists() or path.read_bytes() != original:
                    write_atomically(project.root, path, original)
            except OSError:
                logger.exception("Could not restore %s after a failed time change", path)
        for folder in checkpoints:
            try:
                rmtree(folder)
            except OSError:
                logger.exception("Could not remove the autosave %s after a failed time change", folder)
        raise


def campaigns_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter()

    @router.put("/api/campaigns/{campaign_id}/date")
    def set_campaign_date(campaign_id: Slug, date: StoryDate) -> Campaign:
        with campaign_change(campaign_id):
            campaign = project.campaign(campaign_id)
            campaign.date = date
            project.save_campaign(campaign)
            return campaign

    @router.put("/api/campaigns/{campaign_id}/offscreen")
    def set_campaign_offscreen(campaign_id: Slug, setting: OffscreenSetting) -> Campaign:
        with campaign_change(campaign_id):
            campaign = project.campaign(campaign_id)
            campaign.offscreen = setting.enabled
            project.save_campaign(campaign)
            return campaign

    @router.put("/api/campaigns/{campaign_id}/played")
    def set_campaign_played(campaign_id: Slug, choice: PlayedChoice) -> Campaign:
        """Choose whom to play in the next scenes; the choice waits while a scene of the campaign is open."""
        with campaign_change(campaign_id):
            campaign = project.campaign(campaign_id)
            if project.open_scene(campaign.id) is not None:
                raise AppError("error.campaign.played_scene_open", status_code=409)
            project.check_played(campaign, choice.played)
            campaign.played = choice.played
            project.save_campaign(campaign)
            return campaign

    def check_time_date(campaign: Campaign, since: StoryDate | None) -> None:
        if since is not None and since != campaign.date:
            raise AppError("error.time.date_changed", status_code=409)

    @router.post("/api/campaigns/{campaign_id}/time")
    def pass_campaign_time(campaign_id: Slug, advance: CampaignTime) -> Campaign:
        with whole_campaign(campaign_id):
            campaign = project.campaign(campaign_id)
            check_time_date(campaign, advance.since)
            if any(scene.campaign == campaign_id for scene in project.summaries()):
                raise AppError("error.time.has_scenes", status_code=409)
            campaign.date = advance.apply(campaign.date)
            project.save_campaign(campaign)
            return campaign

    def move_time(
        session_id: Slug, advance: TimeProgress, *, ending: bool = False, next_scene: SceneSelection | None = None,
    ) -> SceneTime:
        campaign_id = project.read(session_id).campaign
        with whole_campaign(campaign_id):
            session = project.read(session_id)
            campaign = project.campaign(campaign_id)
            check_time_date(campaign, advance.since)
            if advance.expected_updated_at is not None and session.updated_at != advance.expected_updated_at:
                raise AppError("error.scene.changed", status_code=409)
            if ending and session.closed:
                raise SceneClosed("error.scene.already_closed")
            if not ending and any(scene.campaign == campaign_id and not scene.closed for scene in project.summaries()):
                raise AppError("error.time.scene_open", status_code=409)

            arrived = campaign.model_copy(update={"date": advance.apply(campaign.date)})
            next_session = None
            plan = OffscreenPlan(actions=advance.actions, settled=advance.settled)
            files = time_files(project, session, plan)
            if next_scene is not None:
                if next_scene.campaign != campaign_id:
                    raise AppError("error.scene.changed", status_code=409)
                project.check_no_open_scene(campaign_id, closing=session.id)
                if advance.note and not advance.actions and not next_scene.time_note:
                    next_scene = next_scene.model_copy(update={"time_note": advance.note})
                next_session = project.prepare_scene(next_scene, arrived, partial(
                    adapt_opening, project, read_settings, provider_factory, actions=advance.actions,
                ), actions=[OpeningAction.model_validate(action.model_dump()) for action in advance.actions])
                files.append(project.scene_path(next_session))

            # Keep the archives stable through the snapshot, writes and any rollback, in checkpoint lock order.
            with WORLD_LOCK, ARCHIVE_LOCK, time_writes(project, files) as new_checkpoints:
                def checkpoint(saved_scene: Session, name: str) -> None:
                    saved = save_checkpoint(project, saved_scene.id, "auto", name)
                    new_checkpoints.append(checkpoints_dir(project, campaign) / saved.id)

                if ending:
                    checkpoint(session, "Fine scena")
                if plan.actions or plan.settled:
                    apply_offscreen(project, session, plan, language=read_settings().language, date=arrived.date)

                if ending:
                    # Closed first, so the autosave of the next scene never holds two open scenes.
                    project.close_scene(session)
                    if next_session is not None:
                        project.save(next_session)
                        arrived.played = next_session.played
                    project.save_campaign(arrived)
                    if next_session is not None:
                        checkpoint(next_session, "Inizio scena")
                else:
                    project.save_campaign(arrived)
            if ending:
                # After the change, so a failed one leaves the earlier autosaves in place.
                prune_autosaves(project, campaign)
            return SceneTime(session=session, campaign=arrived, next_session=next_session)

    def after_offscreen(session_id: Slug, advance: TimeProgress, arrived: Campaign) -> None:
        """Who acted or took part in the meantime updates how they are now, from the memories of the actions."""
        if not advance.actions:
            return
        session = project.read(session_id).model_copy(update={"date": arrived.date})
        actors = action_actors(project, session)
        names = [name for action in advance.actions for name in (action.who, *(person.who for person in action.participants))]
        acted = dict.fromkeys(slug for name in names if (slug := actor_of(actors, name)))
        update_after_offscreen(project, read_settings(), provider_factory, session, acted)

    def timed_time_change(
        task: str, session_id: Slug, advance: TimeProgress, next_scene: SceneSelection | None = None,
    ) -> SceneTime:
        """Move the time and update who acted meanwhile, logging how long the player waits for each part."""
        started = monotonic()
        result = move_time(session_id, advance, ending=task == "end_scene", next_scene=next_scene)
        moved = monotonic()
        after_offscreen(session_id, advance, result.campaign)
        append_memory_log(project, {
            "time": datetime.now(UTC).isoformat(timespec="seconds"), "task": task, "session": session_id,
            "actions": len(advance.actions), "opening": next_scene is not None,
            "seconds_time": elapsed(started, moved), "seconds_now": elapsed(moved), "seconds": elapsed(started),
        })
        return result

    @router.post("/api/sessions/{session_id}/end")
    def end_scene(session_id: Slug, advance: EndSceneProgress) -> SceneTime:
        return timed_time_change("end_scene", session_id, advance, advance.next_scene)

    @router.post("/api/sessions/{session_id}/time")
    def pass_time(session_id: Slug, skip: TimeProgress) -> SceneTime:
        return timed_time_change("pass_time", session_id, skip)

    @router.post("/api/campaigns", status_code=status.HTTP_201_CREATED)
    def start_campaign(request: CampaignRequest) -> Campaign:
        return project.create_campaign(request)

    @router.get("/api/campaigns/{campaign_id}")
    def campaign_info(campaign_id: Slug) -> Campaign:
        return project.campaign(campaign_id)

    @router.put("/api/campaigns/{campaign_id}")
    def change_campaign(campaign_id: Slug, change: CampaignChange) -> Campaign:
        with campaign_change(campaign_id):
            campaign = project.campaign(campaign_id)
            project.check_campaign_name(campaign.world, change.name, campaign.id)
            campaign.name = change.name
            campaign.direction = change.direction
            project.save_campaign(campaign)
            return campaign

    return router
