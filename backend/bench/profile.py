"""The profile task: how a character's «Now» on its card and its relationships change after the memories of a scene."""
import json
import shutil
import time
from datetime import datetime

from app.core.storage import Project
from app.llm.provider import Settings
from app.memories.archive import read_scene_archive
from app.memories.now import NOW_FIELDS
from app.memories.profiles import scene_end, update_profile
from bench.common import Attempt, memory_profile, provider_factory
from bench.judge import PROFILE_INSTRUCTIONS, ProfileVerdict


NAME = "profile"
INSTRUCTIONS = PROFILE_INSTRUCTIONS
VERDICT = ProfileVerdict
# The judge always finds a detail of the scene that the «Now» does not hold: currency only compares models.
COMPARED_ONLY = {"current"}


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def rewind(project: Project, session, character: str, scene: str) -> tuple[list[str], list[str]]:
    """Put the character's card and archive as they were before the scene's profile update.

    The card is the one the update first saw, the memories of the earlier scenes are already read and the scene's
    memories are new. Return the texts of the memories already read and of the new ones.
    """
    card_path = project.card_path(session.cards, character)
    memories_path = card_path.with_name("memories.json")
    # The first rewind keeps the whole history: later cases of the same character start from it.
    original_path = card_path.with_name("memories.original.json")
    if not original_path.exists():
        shutil.copy(memories_path, original_path)
    data = json.loads(original_path.read_text(encoding="utf-8"))
    first = next(change for change in data["card_history"] if change["session"] == scene)
    cutoff = moment(first["created_at"])
    earlier = {change["session"] for change in data["card_history"] if moment(change["created_at"]) < cutoff} - {scene}
    entries = [entry for entry in data["entries"] if entry["status"] == "approved" and (
        entry["session"] in earlier or entry["session"] == scene)]
    data["entries"] = entries
    data["profile"] = [version for version in data["profile"] if moment(version["created_at"]) < cutoff]
    data["card_history"] = [change for change in data["card_history"] if moment(change["created_at"]) < cutoff]
    data["profile_read"] = [entry["id"] for entry in entries if entry["session"] in earlier]
    data["profile_run"] = None
    memories_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    card_path.write_text(first["before"], encoding="utf-8")
    return [entry["text"] for entry in entries if entry["session"] in earlier], [
        entry["text"] for entry in entries if entry["session"] == scene]


def now_fields(project: Project, session, character: str) -> dict:
    data = project.card_data(session.cards, character)
    return {name: getattr(data, name) for name in NOW_FIELDS}


def attempt(project: Project, settings: Settings, case: dict, model: str | None) -> Attempt:
    """Update the character's profile with the scene's memories and report what changed on the card."""
    session = project.read(case["scene"])
    character = case["character"]
    read, new = rewind(project, session, character, case["scene"])
    before = now_fields(project, session, character)
    relationships_before = len(read_scene_archive(project, session, character).profile)
    profile = memory_profile(settings, model)
    started = time.monotonic()
    update_profile(project, settings.model_copy(update={"memory": profile}), provider_factory, session, character)
    seconds = time.monotonic() - started
    after = now_fields(project, session, character)
    archive = read_scene_archive(project, session, character)
    proposed = [
        {"person": version.person, "bond": version.bond, "text": version.text}
        for version in archive.profile[relationships_before:] if version.person
    ] + [{"section": version.section, "text": version.text} for version in archive.profile[relationships_before:]
         if version.section and version.section != "relationship"]
    sources = {
        "character": project.npc_name(session, character), "memories_already_read": read, "new_memories": new,
        "end_of_the_scene": scene_end(project, session),
        "now_before": before, "now_after": after, "proposed_changes": proposed,
        **({"note": case["note"]} if case.get("note") else {}),
    }
    lines = [f"{name}: {json.dumps(after[name], ensure_ascii=False)}" for name in NOW_FIELDS if after[name] != before[name]]
    lines += [f"proposal: {json.dumps(item, ensure_ascii=False)}" for item in proposed]
    return Attempt(lines or ["no change"], seconds, [], sources)
