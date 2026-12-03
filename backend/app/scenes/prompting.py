import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any, get_args

from app.core.models import ProjectDataError, Session, Slug
from app.core.prompts import PromptName, names_text, prompt_rules, prompt_text
from app.core.storage import Project
from app.i18n import AppError, Language
from app.llm.memory_log import record_analysis
from app.llm.provider import ChatMessage, ChatProvider, GameProfile, ProviderError, Settings, generate_chat
from app.llm.tokens import estimate_tokens
from app.memories.narrator import memory_context
from app.memories.scene_analysis import analyze_scene_memories
from app.scenes.context import ContextError, out_of_game_tag
from app.world.knowledge import knowledge_section
from app.world.offscreen import OffscreenAction
from app.world.state import analyze_scene_world, world_context


logger = logging.getLogger(__name__)


def out_of_game_answer(text: str) -> str:
    """The first paragraph of the narrator's out-of-game answer.

    The answer is one or two sentences: a small model sometimes appends narration or repeats its instructions after it.
    """
    answer = text.strip()
    # The marker of any language: older exchanges of the transcript may have been played in another one.
    for language in get_args(Language):
        answer = answer.removeprefix(out_of_game_tag(language)).strip()
    first = re.split(r"\n\s*\n", answer, maxsplit=1)[0].strip()
    return text if first.startswith("*") else first


def group_instructions(language: Language, prompt: PromptName, names: list[str], *, turns: bool = False) -> str:
    """An entrance or exit prompt for the named NPCs, asking to present several of them together.

    In a scene in turns the narrator leaves their own actions to everyone who plays their own turns; otherwise to the
    player.
    """
    together = " " + prompt_text("entrance.together", language) if len(names) > 1 else ""
    autonomy = prompt_text("autonomy.turns" if turns else "autonomy.player", language)
    return prompt_rules(prompt, language, names=names_text(language, names), together=together, autonomy=autonomy)


def recorded_state(project: Project, session: Session, settings: Settings) -> str:
    """What the narrator receives from the campaign: the world state and, unless the NPCs play their own turns, their
    memories."""
    sections = []
    budget = min(1024, settings.game.options.num_ctx // 10)
    sources = [("world state", world_context)]
    if session.mode != "turns":
        sources.append(("memories", memory_context))
    for name, build in sources:
        try:
            sections.append(build(project, session, budget, settings.language))
        except (ProjectDataError, OSError) as error:
            logger.warning("Could not load %s for scene %s. %s", name, session.id, error)
    return "\n\n".join(section for section in sections if section)


def scene_prompt(
    project: Project, session: Session, recorded: str, settings: Settings, *,
    entering: list[Slug] | None = None, leaving: list[Slug] | None = None,
) -> str:
    scene = project.prompt(
        session, settings.language, verbosity=settings.verbosity, entering=entering or (), leaving=leaving or ())
    present = [
        character for character in session.characters
        if character not in session.character_exits or character in (leaving or ())
    ]
    knowledge = ""
    # In a scene in turns what each NPC knows of the others reaches only its own turns.
    if session.mode != "turns":
        try:
            knowledge = knowledge_section(project, session, present, settings.language)
        except (ProjectDataError, OSError) as error:
            logger.warning("Could not load what the characters know of each other for scene %s. %s", session.id, error)
    return "\n\n".join(part for part in (scene, knowledge, recorded) if part)


def adapt_opening(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
    session: Session, opening: str, actions: list[OffscreenAction] | None = None,
) -> str:
    settings = read_settings()
    system = scene_prompt(project, session, recorded_state(project, session, settings), settings)
    location = " › ".join(project.scene_location_names(session))
    text = partial(prompt_text, language=settings.language)
    if actions:
        changes = json.dumps([action.model_dump() for action in actions], ensure_ascii=False)
        system += f"\n\n{text('opening.actions')}\n{changes}"
    first_action = text("opening.first_action_turns" if session.mode == "turns" else "opening.first_action")
    task = f"{text('opening.task')}\n{prompt_rules('opening', settings.language, first_action=first_action)}"
    request = text("opening.request", location=location, opening=opening)
    messages: list[ChatMessage] = [
        {"role": "system", "content": f"{system}\n\n{task}"},
        {"role": "user", "content": request},
    ]
    if estimate_tokens(messages) > settings.game.options.num_ctx - settings.game.options.num_predict:
        raise ContextError("error.opening.context_too_small")
    result = generate_chat(provider_factory(settings.game), messages)
    if result.done_reason == "length":
        raise ProviderError("error.opening.truncated")
    if not result.content.strip():
        raise ProviderError("error.opening.empty")
    return result.content.strip()


def record_summary(project: Project, session_id: Slug, record: dict[str, Any]) -> None:
    """Keep a compaction summary of the Memory profile among the training data."""
    record_analysis(project, {
        "time": datetime.now(UTC).isoformat(timespec="seconds"), "session": session_id, **record,
    }, collecting=True)


def consolidate_scene(
    project: Project, provider_factory: Callable[[GameProfile], ChatProvider],
    session_id: Slug, settings: Settings, message_limit: int,
) -> None:
    """Propose memories and world changes for the turns about to be summarized.

    During regeneration, message_limit excludes the reply being replaced.
    A failure leaves those turns to the summary, so the turn goes on.
    """
    analysis = [
        (f"memories of {character}", partial(
            analyze_scene_memories, language=settings.language, character=character,
            collecting=settings.memory_data_collection, voice=settings.memory_voice,
        ))
        for character in project.read(session_id).characters
    ]
    analysis.append(("world state", partial(
        analyze_scene_world, language=settings.language, collecting=settings.memory_data_collection,
    )))
    for name, analyze in analysis:
        try:
            analyze(project, session_id, settings.memory, provider_factory, message_limit=message_limit)
        except (AppError, OSError) as error:
            logger.warning("Could not update %s before compacting scene %s. %s", name, session_id, error)
