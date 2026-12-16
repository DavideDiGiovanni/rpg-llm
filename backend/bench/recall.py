"""The recall task: the memories a character proposes after a closed scene."""
import time
from difflib import SequenceMatcher

from app.core.models import scene_character
from app.core.prompts import prompt_text
from app.core.storage import Project, intro, without_title
from app.llm.provider import Settings
from app.memories.models import MemoryState
from app.memories.prompts import memory_instructions, priorities_source
from app.memories.recall import recall
from app.memories.scene_analysis import analysis_stop
from app.scenes.transcript import transcript_items
from app.world.knowledge import prior_knowledge, public_face
from bench.common import Attempt, memory_profile, provider_factory
from bench.judge import RECALL_INSTRUCTIONS, RecallVerdict


NAME = "recall"
INSTRUCTIONS = RECALL_INSTRUCTIONS
VERDICT = RecallVerdict
# Even the best model leaves out details, so the judge always finds something to add: completeness only compares models.
COMPARED_ONLY = {"complete"}
# Two memories of one scene this similar are the same episode told twice.
DUPLICATE_RATIO = 0.6


def attempt(project: Project, settings: Settings, case: dict, model: str | None) -> Attempt:
    """The memories the Memory model proposes for the case, with the deterministic failures and the judge's sources."""
    profile = memory_profile(settings, model)
    session = project.read(case["scene"])
    character = scene_character(session, case["character"])
    joined_at = session.character_starts.get(character, 0)
    stop = analysis_stop(session, character, joined_at, None)
    npc = project.npc_name(session, character)
    others = [other for other in session.characters if other != character]
    authors = project.scene_authors(session)
    if authors is not None:
        authors = {**authors, character: prompt_text("memory.self_role", settings.language, npc=npc)}
    npc_intro = intro(without_title(project.card_body(session.cards, character)))
    started = time.monotonic()
    batches = recall(
        session, npc, MemoryState(), stop, profile, provider_factory, lambda record: None, language=settings.language,
        instructions=memory_instructions(settings.language),
        location=" › ".join(project.scene_location_names(session)),
        others=[project.npc_name(session, other) for other in others], joined_at=joined_at,
        exit_message=session.character_exits.get(character),
        npc_intro=npc_intro, authors=authors,
        speech=project.card_data(session.cards, character).speech,
        priorities=priorities_source(project, session, character),
        prior_knowledge=prior_knowledge(project, session.cards, public_face(project, session.cards, character), others),
    )
    entries = [entry for batch in batches for entry in batch.additions]
    seconds = time.monotonic() - started
    sources = {
        "character": npc, "who_the_character_is": npc_intro,
        "what_the_character_lived": transcript_items(session, joined_at, stop, authors=authors),
        "memories_proposed": [entry.text for entry in entries],
        **({"note": case["note"]} if case.get("note") else {}),
    }
    lines = [f"[{entry.intensity:8} {len(entry.text):3}] {entry.text}" for entry in entries]
    return Attempt(lines, seconds, check(case, entries), sources)


def check(case: dict, entries: list) -> list[str]:
    """The failures of the deterministic checks, as short sentences: too many memories and duplicates."""
    texts = [entry.text for entry in entries]
    failures = []
    limit = case.get("max_memories")
    if limit is not None and len(texts) > limit:
        failures.append(f"{len(texts)} memories, at most {limit}")
    for first, second in ((a, b) for index, a in enumerate(texts) for b in texts[index + 1:]):
        if SequenceMatcher(None, first.lower(), second.lower()).ratio() > DUPLICATE_RATIO:
            failures.append(f"duplicate: «{first[:50]}…» and «{second[:50]}…»")
    return failures


