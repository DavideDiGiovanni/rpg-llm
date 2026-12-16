"""Synthetic long campaign: builds one from invented data, with no model, and measures what grows with its length.

The scenes, the memories and the portraits are written by code into a temporary project; the measures call the
routes of the real app (scene list, End scene, Pass time, galleries, memories, context, saves, export). Nothing is
saved in the repository.

    ./rpg longcampaign [--scenes N] [--npcs N] [--checkpoints 25,50,100] [--keep]
"""
import argparse
import io
import random
import shutil
import tempfile
import time
from pathlib import Path

from PIL import Image

from app.campaign.checkpoints import prune_autosaves, save_checkpoint
from app.campaign.portraits import Owner, store_portrait
from app.campaign.routes import EndSceneProgress, TimeProgress
from app.core.models import CampaignRequest, Message, SceneSelection
from app.core.storage import Project
from app.main import create_app
from app.memories.archive import ARCHIVE_LOCK, read_archive, save_archive
from app.memories.models import MemoryEntry, MemoryEvidence, ProfileVersion
from app.paths import REPO_ROOT


LOCATIONS = 12
SCENE_EXCHANGES = 18
CAST_PER_SCENE = 4
MEMORIES_PER_CHARACTER_AND_SCENE = 3
PORTRAITS_PER_CHARACTER = 3
PROFILE_EVERY_SCENES = 5
SENTENCES = [
    "*{a} looks at {b} for a long moment and lowers their voice.* «The council will not wait for the harvest, and {b} knows it.»",
    "«I saw the carts leave before dawn,» *says {a}.* «Nobody at the gate wrote them in the register.»",
    "*{b} puts the lantern on the table and shrugs.* «Ask {a}: the toll was changed again last week, and not for the better.»",
    "*The rain on the roof grows louder. {a} waits, then steps closer to the fire.* «We keep saying we will talk about it later.»",
]
MEMORY_TEXTS = [
    "I told {b} what I had seen at the bridge gate, and {b} promised to speak to the council before the harvest market.",
    "{b} asked me again about the toll and I did not answer; I still do not know whom {b} works for.",
    "I shared my bread with {b} under the guard post roof and we agreed to meet again at the next market.",
]


def fake_png(seed: int) -> bytes:
    """A 512x512 noisy image: a real portrait weighs far more than a flat one."""
    generator = random.Random(seed)
    image = Image.new("RGB", (512, 512))
    image.putdata([tuple(generator.randrange(256) for _ in range(3)) for _ in range(512 * 512)])
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def write_world(root: Path, npcs: int) -> None:
    world = root / "worlds" / "synthetic"
    world.mkdir(parents=True)
    (world / "world.md").write_text("# Synthetic\n\nA mountain valley of towns, tolls and council quarrels.\n", encoding="utf-8")
    for index in range(LOCATIONS):
        folder = world / "locations" / f"place-{index}"
        folder.mkdir(parents=True)
        (folder / "card.md").write_text(f"# Place {index}\n\nA town of the valley, number {index}.\n", encoding="utf-8")
        (folder / "opening.md").write_text(f"*The light of place {index} falls on the square.*\n", encoding="utf-8")
    for index in range(npcs):
        folder = world / "characters" / f"npc-{index}"
        folder.mkdir(parents=True)
        (folder / "card.md").write_text(
            f"# Npc {index}\n\nNpc {index} lives in place {index % LOCATIONS}. Speaks little and keeps accounts.\n",
            encoding="utf-8",
        )
    played = world / "characters" / "wanderer"
    played.mkdir()
    (played / "card.md").write_text("# Wanderer\n\n## Appearance\n\nA waxed cloak and muddy boots.\n", encoding="utf-8")


def scene_messages(generator: random.Random, names: list[str]) -> list[Message]:
    messages = []
    for exchange in range(SCENE_EXCHANGES):
        first, second = generator.sample(names, 2)
        text = generator.choice(SENTENCES).format(a=first, b=second)
        messages.append(Message(role="user", content=f"*I answer {first}.* «{text[:140]}»", author="wanderer"))
        messages.append(Message(role="assistant", content=" ".join([text] * 3), author=generator.choice(names)))
    return messages


def write_memories(project, session, generator: random.Random, scene_number: int) -> None:
    cards = session.cards
    for character in session.characters:
        with ARCHIVE_LOCK:
            archive = read_archive(project, cards, character)
            others = [name for name in session.characters if name != character] or ["Lia"]
            for index in range(MEMORIES_PER_CHARACTER_AND_SCENE):
                text = generator.choice(MEMORY_TEXTS).format(b=generator.choice(others).title())
                number = 2 * (index + 1)
                archive.entries.append(MemoryEntry(
                    id=f"{session.id[:8]}-{character}-{index}", text=text, source="lived in first person", status="approved",
                    session=session.id, message_numbers=[number],
                    evidence=[MemoryEvidence(message_number=number, quote=session.messages[number - 1].content[:100])],
                    origin="scene", intensity=generator.choice(["light", "light", "strong", "indelible"]),
                    story_date=session.date, voice="first", gist=text[:60],
                ))
            archive.analyzed[session.id] = len(session.messages)
            if scene_number % PROFILE_EVERY_SCENES == 0:
                archive.profile.append(ProfileVersion(
                    id=f"{session.id[:8]}-{character}-p", person=generator.choice(others).title(),
                    text="I trust them a little more after each market, but I keep my accounts to myself. " * 3,
                    origin="model", status="approved", created_at=session.updated_at, section="relationship",
                ))
            save_archive(project, cards, character, archive)


def directory_size(path: Path) -> int:
    return sum(file.stat().st_size for file in path.rglob("*") if file.is_file())


def megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


def timed(call, repeats: int = 3) -> tuple[float, object]:
    """The best of a few calls, in seconds, and the last result."""
    best, result = float("inf"), None
    for _ in range(repeats):
        started = time.perf_counter()
        result = call()
        best = min(best, time.perf_counter() - started)
    return best, result


def all_routes(app):
    """The routes of the app, including those of its routers: FastAPI keeps an included router as one route."""
    def walk(routes):
        for route in routes:
            router = getattr(route, "original_router", None)
            if router is None:
                yield route
            else:
                yield from walk(router.routes)
    return list(walk(app.routes))


def never_a_model(_profile):
    raise RuntimeError("the synthetic campaign never calls a model")


class Campaign:
    def __init__(self, root: Path, npcs: int):
        write_world(root, npcs)
        (root / "config").mkdir()
        shutil.copy(REPO_ROOT / "config" / "settings.example.json", root / "config" / "settings.json")
        self.root = root
        self.project = Project(root)
        self.npcs = npcs
        self.generator = random.Random(1)
        self.campaign = self.project.create_campaign(CampaignRequest(name="Long", world="synthetic"))
        self.routes = {
            (next(iter(route.methods)), route.path): route.endpoint
            for route in all_routes(create_app(root, never_a_model)) if hasattr(route, "methods")
        }
        self.end_seconds: list[float] = []
        self.scene = None
        self.scenes_done = 0

    def route(self, method: str, path: str):
        return self.routes[(method, path)]

    def open_scene(self):
        number = self.scenes_done
        cast = [f"npc-{(number * 3 + offset) % self.npcs}" for offset in range(CAST_PER_SCENE)]
        selection = SceneSelection(
            campaign=self.campaign.id, location=f"place-{number % LOCATIONS}", characters=cast, played="wanderer",
        )
        self.scene = self.project.create(selection)
        save_checkpoint(self.project, self.scene.id, "auto", "Scene start")
        prune_autosaves(self.project, self.project.campaign(self.campaign.id))
        self.scene.messages += scene_messages(self.generator, [name.title() for name in cast])
        self.project.save(self.scene)

    def close_scene(self):
        self.scenes_done += 1
        write_memories(self.project, self.scene, self.generator, self.scenes_done)
        started = time.perf_counter()
        self.route("POST", "/api/sessions/{session_id}/end")(
            self.scene.id, EndSceneProgress(kind="giorni", days=self.generator.randint(1, 3)),
        )
        self.end_seconds.append(time.perf_counter() - started)

    def add_portraits(self, characters: list[str]) -> None:
        for character in characters:
            for version in range(PORTRAITS_PER_CHARACTER):
                owner = Owner(self.campaign.world, "characters", character, self.campaign.id)
                store_portrait(self.project, owner, fake_png(hash((character, version)) & 0xFFFF))

    def measure(self) -> list[str]:
        project, campaign_id = self.project, self.campaign.id
        self.open_scene()
        archives = sorted(
            (path.stat().st_size, path.parent.name) for path in
            (self.root / "worlds" / "synthetic" / "campaigns" / campaign_id / "characters").glob("*/memories.json")
        )
        context_seconds, context = timed(lambda: self.route("GET", "/api/sessions/{session_id}/context")(self.scene.id))
        worst_character = archives[-1][1]
        memories_seconds, memories = timed(lambda: self.route(
            "GET", "/api/campaigns/{campaign_id}/characters/{character}/memories")(campaign_id, worst_character))
        prompt_seconds, prompt = timed(lambda: self.route(
            "GET", "/api/campaigns/{campaign_id}/characters/{character}/memories/prompt")(campaign_id, self.scene.characters[0]))
        sessions_seconds, sessions = timed(lambda: self.route("GET", "/api/sessions")())
        library_seconds, _ = timed(lambda: self.route("GET", "/api/library")())
        gallery_seconds, _ = timed(lambda: [
            self.route("GET", "/api/campaigns/{place}/characters/{slug}/portraits")(campaign_id, f"npc-{index}")
            for index in range(self.npcs)
        ], repeats=1)
        close_scene_started = self.scene
        project.close_scene(close_scene_started)
        time_seconds, _ = timed(lambda: self.route("POST", "/api/sessions/{session_id}/time")(
            self.scene.id, TimeProgress(kind="giorni", days=1)), repeats=1)
        manual_seconds, _ = timed(lambda: save_checkpoint(project, self.scene.id, "manual", "Measure"), repeats=1)
        campaign_dir = project.campaign_dir(self.campaign.world, campaign_id)
        export_seconds, export = timed(lambda: self.route("GET", "/api/campaigns/{campaign_id}/export")(campaign_id), repeats=1)
        autosaves = [path for path in (campaign_dir / "checkpoints").iterdir() if path.is_dir()]
        recent_end = self.end_seconds[-10:]
        return [
            (
                f"| {self.scenes_done} | {len(sessions)} scenes: {sessions_seconds * 1000:.0f} ms | library: {library_seconds * 1000:.0f} ms |"
                f" galleries ({self.npcs}): {gallery_seconds * 1000:.0f} ms | End scene: {sum(recent_end) / len(recent_end):.2f} s |"
                f" Pass time: {time_seconds * 1000:.0f} ms |"
            ),
            (
                f"|   | scene context: {context.estimated_tokens} of {context.context_limit} tokens ({context_seconds * 1000:.0f} ms) |"
                f" biggest archive {worst_character}: {megabytes(archives[-1][0])},"
                f" {len(memories.entries)} memories, read {memories_seconds * 1000:.0f} ms |"
                f" turn memories: {prompt.tokens if prompt else 0} of {prompt.budget if prompt else 0} tokens ({prompt_seconds * 1000:.0f} ms) |"
            ),
            (
                f"|   | campaign {megabytes(directory_size(campaign_dir))} | saves ({len(autosaves)} dirs, one"
                f" {megabytes(directory_size(autosaves[0]))}): manual save {manual_seconds:.2f} s |"
                f" export {Path(export.path).stat().st_size / 1_000_000:.1f} MB in {export_seconds:.2f} s |"
            ),
        ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scenes", type=int, default=100)
    parser.add_argument("--npcs", type=int, default=40)
    parser.add_argument("--checkpoints", default="25,50,100", help="scene counts where the measures are taken")
    parser.add_argument("--keep", action="store_true", help="keep the temporary project and print its path")
    arguments = parser.parse_args()
    points = {int(point) for point in arguments.checkpoints.split(",")}
    directory = Path(tempfile.mkdtemp(prefix="long-campaign-"))
    try:
        campaign = Campaign(directory, arguments.npcs)
        campaign.add_portraits([f"npc-{index}" for index in range(arguments.npcs)])
        print(f"{arguments.npcs} NPCs, {PORTRAITS_PER_CHARACTER} portraits each, {SCENE_EXCHANGES * 2} messages per scene\n")
        while campaign.scenes_done < arguments.scenes:
            campaign.open_scene()
            campaign.close_scene()
            if campaign.scenes_done in points:
                print("\n".join(campaign.measure()), flush=True)
    finally:
        if arguments.keep:
            print(f"\nProject kept in {directory}")
        else:
            shutil.rmtree(directory, ignore_errors=True)


if __name__ == "__main__":
    main()
