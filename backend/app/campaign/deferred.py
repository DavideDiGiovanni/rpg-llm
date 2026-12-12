"""The analyses of the scenes closed with Save and continue, queued per campaign and run one model call at a time.

The queue lives in each campaign's folder, so it resumes when the app starts again. The analyses are incremental, so a
scene interrupted midway starts again from what it has not analyzed yet.
"""
import logging
from collections.abc import Callable, Collection
from pathlib import Path
from threading import Event, Lock, Thread

from fastapi import APIRouter
from pydantic import BaseModel, Field, ValidationError

from app.core.models import Campaign, ProjectDataError, Slug
from app.core.storage import Project
from app.i18n import AppError, translate
from app.llm.provider import BACKGROUND, ChatProvider, GameProfile, Settings
from app.llm.settings_api import chatgpt_local, interface_language
from app.memories.archive import read_scene_archive
from app.memories.profiles import update_profile
from app.memories.reorganize import reorganize_memories
from app.memories.scene_analysis import analyze_scene_memories
from app.world.state import analyze_scene_world


QUEUE_FILE = "analysis_queue.json"
QUEUE_LOCK = Lock()
logger = logging.getLogger(__name__)


class QueuedScene(BaseModel):
    scene: Slug
    # Whether Save and continue came from this computer, which alone may use the ChatGPT profiles.
    local: bool = False
    # The characters of the next scene: analyzed first, since their next turn needs what they just lived.
    first: list[Slug] = Field(default_factory=list)
    done: bool = False
    error: str | None = None


class AnalysisQueue(BaseModel):
    scenes: list[QueuedScene] = Field(default_factory=list)


class DeferredScene(BaseModel):
    """A queued scene as the page shows it: its analyses done out of the total, or why they stopped."""

    scene: Slug
    characters: list[Slug]
    done: int
    total: int
    finished: bool
    error: str | None = None


def queue_path(project: Project, campaign: Campaign) -> Path:
    return project.campaign_dir(campaign.world, campaign.id) / QUEUE_FILE


def read_queue(project: Project, campaign: Campaign) -> AnalysisQueue:
    path = queue_path(project, campaign)
    try:
        return AnalysisQueue.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return AnalysisQueue()
    except ValidationError:
        logger.warning("Ignoring the unreadable analysis queue %s.", path)
        return AnalysisQueue()


def save_queue(project: Project, campaign: Campaign, queue: AnalysisQueue) -> None:
    path = queue_path(project, campaign)
    if queue.scenes:
        path.write_text(queue.model_dump_json(indent=2), encoding="utf-8")
    else:
        path.unlink(missing_ok=True)


def update_queued(project: Project, campaign: Campaign, scene: Slug, **changes: object) -> None:
    with QUEUE_LOCK:
        queue = read_queue(project, campaign)
        for item in queue.scenes:
            if item.scene == scene:
                for key, value in changes.items():
                    setattr(item, key, value)
        save_queue(project, campaign, queue)


def drop_queued(project: Project, campaign: Campaign, scene: Slug) -> None:
    with QUEUE_LOCK:
        queue = read_queue(project, campaign)
        queue.scenes = [item for item in queue.scenes if item.scene != scene]
        save_queue(project, campaign, queue)


def has_pending_proposals(project: Project, scene: Slug) -> bool:
    """Whether the scene's memory proposals, or the profile proposals of its characters, still wait for review."""
    session = project.read(scene)
    for character in session.characters:
        archive = read_scene_archive(project, session, character)
        if any(entry.status == "pending" and entry.session == scene for entry in archive.entries):
            return True
        if any(version.status == "pending" and version.origin == "model" for version in archive.profile):
            return True
    return False


class AnalysisWorker:
    """Runs the queued analyses in a thread of its own, whose model calls let the player's calls go first."""

    def __init__(
        self, project: Project, read_settings: Callable[[], Settings],
        provider_factory: Callable[[GameProfile], ChatProvider],
    ) -> None:
        self.project = project
        self.read_settings = read_settings
        self.provider_factory = provider_factory
        self.wake = Event()
        self.thread: Thread | None = None
        self.start_lock = Lock()
        # The analyses done so far for the scene being analyzed, by scene.
        self.progress: dict[Slug, int] = {}

    def enqueue(self, campaign: Campaign, scene: Slug, *, local: bool, first: Collection[Slug] = ()) -> None:
        with QUEUE_LOCK:
            queue = read_queue(self.project, campaign)
            queue.scenes = [item for item in queue.scenes if item.scene != scene]
            queue.scenes.append(QueuedScene(scene=scene, local=local, first=list(first)))
            save_queue(self.project, campaign, queue)
        self.start()

    def retry(self, campaign: Campaign) -> None:
        with QUEUE_LOCK:
            queue = read_queue(self.project, campaign)
            for item in queue.scenes:
                item.error = None
            save_queue(self.project, campaign, queue)
        self.start()

    def start(self) -> None:
        with self.start_lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = Thread(target=self.run, name="analysis-queue", daemon=True)
                self.thread.start()
        self.wake.set()

    def resume(self) -> None:
        """At startup, go on with the scenes queued before the app stopped."""
        if any(self.next_item(campaign) for campaign in self.project.campaigns()):
            self.start()

    def next_item(self, campaign: Campaign) -> QueuedScene | None:
        with QUEUE_LOCK:
            queue = read_queue(self.project, campaign)
        return next((item for item in queue.scenes if not item.done and item.error is None), None)

    def run(self) -> None:
        BACKGROUND.set(True)
        while True:
            self.wake.clear()
            found = next(
                ((campaign, item) for campaign in self.project.campaigns() if (item := self.next_item(campaign))), None,
            )
            if found is None:
                self.wake.wait()
                continue
            self.analyze(*found)

    def analyze(self, campaign: Campaign, item: QueuedScene) -> None:
        token = chatgpt_local.set(item.local)
        try:
            self.analyze_scene(campaign, item.scene, item.first)
        except (AppError, OSError) as error:
            message = error.message(interface_language(self.project.settings_path)) if isinstance(error, AppError) else None
            logger.warning("The queued analysis of scene %s stopped. %s", item.scene, error)
            update_queued(self.project, campaign, item.scene, error=message or self.failed())
        except Exception:
            logger.exception("The queued analysis of scene %s failed.", item.scene)
            update_queued(self.project, campaign, item.scene, error=self.failed())
        finally:
            chatgpt_local.reset(token)
            self.progress.pop(item.scene, None)

    def failed(self) -> str:
        return translate(interface_language(self.project.settings_path), "error.deferred.failed")

    def analyze_scene(self, campaign: Campaign, scene: Slug, first: Collection[Slug] = ()) -> None:
        try:
            session = self.project.read(scene)
        except (OSError, ProjectDataError):
            drop_queued(self.project, campaign, scene)
            return
        settings = self.read_settings()
        language, collecting = settings.language, settings.memory_data_collection
        self.progress[scene] = 0
        for character in sorted(session.characters, key=lambda character: character not in first):
            analyze_scene_memories(
                self.project, scene, settings.memory, self.provider_factory, language=language, character=character,
                collecting=collecting,
            )
            reorganize_memories(self.project, self.read_settings, self.provider_factory, scene, character, automatic=True)
            # The profile reads the memories approved since its last update, such as those of an earlier queued scene:
            # Save and continue skips the Profile step of End scene.
            update_profile(self.project, settings, self.provider_factory, session, character)
            self.progress[scene] += 1
        analyze_scene_world(
            self.project, scene, settings.memory, self.provider_factory, language=language, collecting=collecting,
        )
        update_queued(self.project, campaign, scene, done=True)

    def status(self, campaign: Campaign) -> list[DeferredScene]:
        """The queued scenes, leaving out the analyzed ones whose proposals are all reviewed."""
        with QUEUE_LOCK:
            queue = read_queue(self.project, campaign)
            kept: list[QueuedScene] = []
            for item in queue.scenes:
                try:
                    if not item.done or has_pending_proposals(self.project, item.scene):
                        kept.append(item)
                except (OSError, ProjectDataError):
                    continue
            if kept != queue.scenes:
                queue.scenes = kept
                save_queue(self.project, campaign, queue)
        scenes = []
        for item in kept:
            characters = self.project.read(item.scene).characters
            total = len(characters) + 1
            done = total if item.done else self.progress.get(item.scene, 0)
            scenes.append(DeferredScene(
                scene=item.scene, characters=characters, done=done, total=total, finished=item.done, error=item.error,
            ))
        return scenes


def deferred_router(project: Project, worker: AnalysisWorker) -> APIRouter:
    router = APIRouter(prefix="/api/campaigns/{campaign_id}/deferred")

    @router.get("")
    def deferred_scenes(campaign_id: Slug) -> list[DeferredScene]:
        return worker.status(project.campaign(campaign_id))

    @router.post("/retry")
    def retry(campaign_id: Slug) -> list[DeferredScene]:
        campaign = project.campaign(campaign_id)
        worker.retry(campaign)
        return worker.status(campaign)

    return router
