from collections.abc import Iterator
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Callable

from fastapi import APIRouter, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.campaign.checkpoints import save_checkpoint
from app.campaign.scene_removal import trash_open_scene
from app.core.models import (
    CharacterNotes,
    Message,
    MessageIndex,
    SceneSelection,
    Session,
    SessionSummary,
    Slug,
    scene_character,
)
from app.core.storage import Project
from app.core.tasks import CLAIMS, Claim, campaign_change
from app.i18n import AppError, translate
from app.llm.provider import ChatProvider, GameProfile, Settings, stream_chat
from app.llm.settings_api import interface_language
from app.memories.archive import read_memories
from app.scenes.context import (
    ContextUsage,
    context_usage,
    model_content,
    needs_compaction,
    prepare_turn,
    record_prompt_usage,
)
from app.scenes.narration import add_variant, last_turn_lock, reply_events
from app.scenes.prompting import (
    CHARACTER_ENTRANCE_INSTRUCTIONS,
    CHARACTER_EXIT_INSTRUCTIONS,
    ENTRANCE_AFTER_PLAYER_INSTRUCTIONS,
    OUT_OF_GAME_INSTRUCTIONS,
    OUT_OF_GAME_REMINDER,
    PASS_TURN_INSTRUCTIONS,
    adapt_opening,
    consolidate_scene,
    group_text,
    out_of_game_answer,
    record_summary,
    recorded_state,
    scene_prompt,
)


MessageCount = MessageIndex
TurnText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PlayerTurn(BaseModel):
    # The player's words, or the optional direction of a passed turn.
    content: TurnText | None = None
    expected_message_count: MessageCount | None = None
    pass_turn: bool = False
    out_of_game: bool = False
    character_intros: list[Slug] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_turn(self) -> "PlayerTurn":
        if not self.pass_turn and self.content is None:
            raise ValueError("Scrivi un turno oppure cedilo al narratore.")
        if self.pass_turn and self.out_of_game:
            raise ValueError("Un turno passato non può essere fuori gioco.")
        if self.character_intros and (self.pass_turn or self.out_of_game):
            raise ValueError("Per far entrare un PNG dopo la tua azione, invia un turno di gioco.")
        if len(set(self.character_intros)) != len(self.character_intros):
            raise ValueError("Ogni PNG può comparire una sola volta.")
        return self


class SceneExit(BaseModel):
    # The narrator message in which the NPC left, the last one they live; without it the narrator narrates the exit.
    message: MessageIndex | None = None
    expected_message_count: MessageCount


class Regeneration(BaseModel):
    expected_message_count: MessageCount
    # A corrected text of the player's last message, when the player edits it before regenerating.
    content: TurnText | None = None
    # The player's direction for the new version.
    direction: TurnText | None = None


class SceneCharacters(BaseModel):
    characters: Annotated[list[Slug], Field(min_length=1)]
    expected_message_count: MessageCount
    # The message from which the NPCs were already present; without it they enter now.
    start: MessageIndex | None = None
    expected_start_content: str | None = None

    @model_validator(mode="after")
    def check_characters(self) -> "SceneCharacters":
        if len(set(self.characters)) != len(self.characters):
            raise ValueError("Ogni PNG può comparire una sola volta.")
        return self


class VariantChoice(BaseModel):
    expected_message_count: MessageCount
    index: Annotated[int, Field(ge=0, strict=True)]


class ReplyEdit(BaseModel):
    expected_message_count: MessageCount
    content: TurnText


class LastTurn(BaseModel):
    editable: bool
    reason: str | None = None


def scenes_router(
    project: Project, read_settings: Callable[[], Settings],
    provider_factory: Callable[[GameProfile], ChatProvider],
) -> APIRouter:
    router = APIRouter()
    # Scenes whose reply the player asked to stop: the text written so far becomes the reply.
    stop_requests: set[str] = set()

    def scene_turn(session_id: Slug) -> Claim:
        """Let one change at a time touch the scene transcript."""
        claim = CLAIMS.claim(("scene", session_id), project.read(session_id).campaign, "error.scene.busy")
        stop_requests.discard(session_id)
        return claim

    def end_turn(claim: Claim, session_id: Slug) -> None:
        stop_requests.discard(session_id)
        claim.release()

    def current_language() -> str:
        return interface_language(project.settings_path)

    @router.get("/api/sessions")
    def sessions() -> list[SessionSummary]:
        return project.summaries()

    @router.post("/api/sessions", status_code=status.HTTP_201_CREATED)
    def start_session(selection: SceneSelection) -> Session:
        with campaign_change(selection.campaign):
            session = project.create(selection, partial(adapt_opening, project, read_settings, provider_factory))
            save_checkpoint(project, session.id, "auto", "Inizio scena")
            return session

    @router.delete("/api/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
    def remove_scene(session_id: Slug) -> None:
        trash_open_scene(project, session_id)

    @router.get("/api/sessions/{session_id}")
    def session_info(session_id: Slug) -> Session:
        return project.read(session_id)

    @router.get("/api/sessions/{session_id}/character")
    def session_character_notes(session_id: Slug, character: Slug | None = None) -> CharacterNotes:
        session = project.read(session_id)
        return project.character_notes(session, scene_character(session, character))

    @router.get("/api/sessions/{session_id}/context")
    def session_context(session_id: Slug) -> ContextUsage:
        session = project.read(session_id)
        settings = read_settings()
        return context_usage(scene_prompt(project, session, recorded_state(project, session, settings), settings), session, settings)

    def open_session(session_id: Slug, expected: int | None) -> Session:
        session = project.read(session_id)
        if session.closed:
            raise AppError("error.scene.closed_open_new", status_code=409)
        if expected is not None and expected != len(session.messages):
            raise AppError("error.scene.changed", status_code=409)
        return session

    def editable_session(session_id: Slug, expected: int) -> Session:
        session = open_session(session_id, expected)
        reason = last_turn_lock(project, session)
        if reason:
            raise AppError(reason, status_code=409)
        return session

    def validate_entrants(session: Session, characters: list[Slug]) -> None:
        if set(characters) & set(session.present_characters()):
            raise AppError("error.scene.character_already_present", status_code=409)
        for character in set(characters) & session.character_exits.keys():
            if read_memories(project, session, character).analyzed_messages < session.character_exits[character]:
                raise AppError("error.scene.exit_memories_pending", status_code=409)
        for character in characters:
            project.card(session.world, "characters", character)

    def narrate(
        claim: Claim, session_id: Slug, session: Session, history: Session, turn: Message,
        finish: Callable[[Session, str], None] | None = None, direction: str | None = None,
    ) -> StreamingResponse:
        """Stream the reply to the turn after history, then update and save the scene.

        The scene stays claimed until the reply ends; an error before the reply releases it at once.
        """
        try:
            settings = read_settings()
            recorded = recorded_state(project, history, settings)
            system = scene_prompt(
                project, history, recorded, settings, entering=turn.character_intros, leaving=turn.character_outros,
            )
            if turn.character_outros:
                names = [project.npc_name(history, character) for character in turn.character_outros]
                system += f"\n\n# Uscita dei PNG\n{group_text(CHARACTER_EXIT_INSTRUCTIONS, names)}"
            elif turn.character_intros:
                names = [project.npc_name(history, character) for character in turn.character_intros]
                instructions = CHARACTER_ENTRANCE_INSTRUCTIONS if turn.opening_pass else ENTRANCE_AFTER_PLAYER_INSTRUCTIONS
                system += f"\n\n# Ingresso dei PNG\n{group_text(instructions, names)}"
            elif turn.opening_pass:
                system += f"\n\n# Turno passato\n{PASS_TURN_INSTRUCTIONS}"
                if turn.direction:
                    system += f"\nIndicazione del giocatore per questo tratto: {turn.direction}"
            elif turn.out_of_game:
                system += f"\n\n# Fuori gioco\n{OUT_OF_GAME_INSTRUCTIONS}"
            if direction:
                system += f"\n\n# Regia per questa versione\nRiscrivi la risposta seguendo questa indicazione del giocatore: {direction}"
            content = model_content(turn)
            if turn.out_of_game:
                content += f"\n\n{OUT_OF_GAME_REMINDER}"
            if needs_compaction(system, history, content, settings):
                consolidate_scene(project, provider_factory, session_id, settings, len(history.messages))
            summary_log = partial(record_summary, project, session_id) if settings.memory_data_collection else None
            prepared = prepare_turn(system, history, content, settings, provider_factory, recorded, summary_log)
            pieces = stream_chat(provider_factory(settings.game), prepared.messages)
        except BaseException:
            end_turn(claim, session_id)
            raise

        def save(text: str, prompt_tokens: int | None) -> Session:
            if turn.out_of_game:
                text = out_of_game_answer(text)
            if finish is None:
                if session.messages:
                    session.messages[-1].drop_variants()
                session.messages.extend((turn, Message(role="assistant", content=text, out_of_game=turn.out_of_game)))
                for character in turn.character_outros:
                    session.character_exits[character] = len(session.messages)
            else:
                finish(session, text)
            session.compaction = prepared.compaction
            record_prompt_usage(session, prepared, settings, prompt_tokens)
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

        def lines() -> Iterator[str]:
            try:
                yield from reply_events(
                    pieces, lambda: session_id in stop_requests, save, settings.language,
                    require_complete=bool(turn.character_intros or turn.character_outros),
                )
            finally:
                end_turn(claim, session_id)

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @router.post("/api/sessions/{session_id}/turn")
    def play_turn(session_id: Slug, turn: PlayerTurn) -> StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, turn.expected_message_count)
            if turn.pass_turn and (not session.messages or session.messages[-1].role != "assistant"):
                raise AppError("error.turn.pass_unavailable", status_code=409)
            if turn.character_intros:
                validate_entrants(session, turn.character_intros)
        except BaseException:
            end_turn(claim, session_id)
            raise

        if turn.pass_turn:
            message = Message(role="user", content="Il giocatore passa il turno.", opening_pass=True, direction=turn.content)
        else:
            message = Message(
                role="user", content=turn.content, out_of_game=turn.out_of_game, character_intros=turn.character_intros,
            )
            for character in turn.character_intros:
                session.add_character(character, len(session.messages) + 1)
        return narrate(claim, session_id, session, session, message)

    @router.post("/api/sessions/{session_id}/characters", response_model=None)
    def add_scene_characters(session_id: Slug, request: SceneCharacters) -> Session | StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, request.expected_message_count)
            validate_entrants(session, request.characters)
            if request.start is not None:
                if request.start >= len(session.messages) or session.messages[request.start].opening_pass:
                    raise AppError("error.scene.character_start_invalid", status_code=422)
                if (request.expected_start_content is not None
                        and session.messages[request.start].content != request.expected_start_content):
                    raise AppError("error.scene.changed", status_code=409)
                for character in request.characters:
                    session.add_character(character, request.start)
                session.updated_at = datetime.now(UTC)
                project.save(session)
                end_turn(claim, session_id)
                return session
            if session.messages and session.messages[-1].role != "assistant":
                raise AppError("error.scene.awaiting_reply", status_code=422)
            names = [project.npc_name(session, character) for character in request.characters]
        except BaseException:
            end_turn(claim, session_id)
            raise

        message = Message(
            role="user", content=group_text("Richiesta fuori gioco: fai entrare in scena {names}.", names),
            opening_pass=True, character_intros=request.characters,
        )
        for character in request.characters:
            session.add_character(character, len(session.messages) + 1)
        return narrate(claim, session_id, session, session, message)

    @router.post("/api/sessions/{session_id}/characters/{character}/exit", response_model=None)
    def exit_scene_character(session_id: Slug, character: Slug, request: SceneExit) -> Session | StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, request.expected_message_count)
            if character not in session.present_characters():
                raise AppError("error.scene.character_absent", status_code=409)
            if request.message is not None:
                if (request.message >= len(session.messages) or session.messages[request.message].role != "assistant"
                        or request.message < session.character_starts[character]):
                    raise AppError("error.scene.character_exit_invalid", status_code=422)
                session.character_exits[character] = request.message + 1
                session.updated_at = datetime.now(UTC)
                project.save(session)
                end_turn(claim, session_id)
                return session
            if not session.messages or session.messages[-1].role != "assistant":
                raise AppError("error.scene.awaiting_reply", status_code=422)
            name = project.npc_name(session, character)
        except BaseException:
            end_turn(claim, session_id)
            raise

        message = Message(
            role="user", content=f"Richiesta fuori gioco: fai uscire di scena {name}.",
            opening_pass=True, character_outros=[character],
        )
        return narrate(claim, session_id, session, session, message)

    @router.post("/api/sessions/{session_id}/regenerate")
    def regenerate(session_id: Slug, request: Regeneration) -> StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = editable_session(session_id, request.expected_message_count)
            message = session.messages[-2]
            if message.opening_pass and (message.character_intros or message.character_outros) and request.content is not None:
                raise AppError("error.turn.character_entrance_edit", status_code=409)
        except BaseException:
            claim.release()
            raise
        if request.content is not None:
            message = message.model_copy(update={"content": request.content, "opening_pass": False, "direction": None})
        history = session.model_copy(update={"messages": session.messages[:-2]})

        def finish(scene: Session, text: str) -> None:
            reply = scene.messages[-1]
            if scene.messages[-2].opening_pass != message.opening_pass:
                reply.content = text
                reply.drop_variants()
            else:
                add_variant(reply, text, request.direction or "")
            scene.messages[-2] = message

        return narrate(claim, session_id, session, history, message, finish, request.direction)

    @router.post("/api/sessions/{session_id}/stop", status_code=status.HTTP_204_NO_CONTENT)
    def stop_reply(session_id: Slug) -> None:
        if CLAIMS.holds(("scene", session_id)):
            stop_requests.add(session_id)

    @router.get("/api/sessions/{session_id}/last-turn")
    def last_turn(session_id: Slug) -> LastTurn:
        reason = last_turn_lock(project, project.read(session_id))
        return LastTurn(editable=reason is None, reason=translate(current_language(), reason) if reason else None)

    @router.put("/api/sessions/{session_id}/variant")
    def choose_variant(session_id: Slug, choice: VariantChoice) -> Session:
        with scene_turn(session_id):
            session = editable_session(session_id, choice.expected_message_count)
            reply = session.messages[-1]
            if choice.index >= len(reply.variants):
                raise AppError("error.reply.variant_not_found", status_code=404)
            selected = reply.variants[choice.index]
            if reply.content != selected:
                reply.content = selected
                session.updated_at = datetime.now(UTC)
                project.save(session)
            return session

    @router.put("/api/sessions/{session_id}/reply")
    def edit_reply(session_id: Slug, edit: ReplyEdit) -> Session:
        with scene_turn(session_id):
            session = editable_session(session_id, edit.expected_message_count)
            reply = session.messages[-1]
            if reply.variants:
                reply.variants[reply.variants.index(reply.content)] = edit.content
            reply.content = edit.content
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    return router
