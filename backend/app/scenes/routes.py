from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.campaign.checkpoints import save_checkpoint
from app.campaign.scene_removal import trash_open_scene
from app.core.models import (
    NARRATOR_SEAT,
    PLAYER_SEAT,
    CharacterNotes,
    Message,
    MessageIndex,
    SceneSelection,
    Session,
    SessionSummary,
    Slug,
    check_scene_size,
    scene_character,
)
from app.core.prompts import names_text, prompt_rules, prompt_text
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
    out_of_game_tag,
    prepare_turn,
    record_prompt_usage,
    turn_content,
)
from app.scenes.narration import add_variant, delete_last, deletion_lock, last_turn_lock, reply_events
from app.scenes.prompting import (
    adapt_opening,
    consolidate_scene,
    group_instructions,
    out_of_game_answer,
    record_summary,
    recorded_state,
    scene_prompt,
)
from app.scenes.turns import (
    character_memories,
    character_system,
    character_turn,
    narrator_turns_section,
    split_marker,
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
    # In a scene in turns: the NPC tells its own exit in the first person, in a turn of its own.
    own_turn: bool = False

    @model_validator(mode="after")
    def check_exit(self) -> "SceneExit":
        if self.own_turn and self.message is not None:
            raise ValueError("Un PNG che racconta la propria uscita non ha un messaggio già scelto.")
        return self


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


class TurnPlay(BaseModel):
    expected_message_count: MessageCount
    # Call the narrator now, starting a new round from it.
    narrator: bool = False
    # The NPCs queued by the player to enter in the narrator's turn.
    character_intros: list[Slug] = Field(default_factory=list)
    # The player's stage direction for the turn, of the narrator or of a character.
    direction: TurnText | None = None

    @model_validator(mode="after")
    def check_intros(self) -> "TurnPlay":
        if len(set(self.character_intros)) != len(self.character_intros):
            raise ValueError("Ogni PNG può comparire una sola volta.")
        return self


class TurnMove(BaseModel):
    expected_message_count: MessageCount
    action: Literal["skip", "take", "pass"]


class PlayerMessage(BaseModel):
    expected_message_count: MessageCount
    content: TurnText


class LastTurn(BaseModel):
    editable: bool
    reason: str | None = None
    # Whether the last message can be deleted, and why not.
    deletable: bool = False
    delete_reason: str | None = None


class MessageDeletion(BaseModel):
    expected_message_count: MessageCount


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
        return project.character_notes(session, scene_character(session, character), current_language())

    @router.get("/api/sessions/{session_id}/context")
    def session_context(session_id: Slug) -> ContextUsage:
        session = project.read(session_id)
        settings = read_settings()
        system = scene_prompt(project, session, recorded_state(project, session, settings), settings)
        return context_usage(system, session, settings, project.scene_authors(session))

    def open_session(session_id: Slug, expected: int | None) -> Session:
        session = project.read(session_id)
        if session.closed:
            raise AppError("error.scene.closed_open_new", status_code=409)
        if expected is not None and expected != len(session.messages):
            raise AppError("error.scene.changed", status_code=409)
        return session

    def turns_session(session_id: Slug, expected: int) -> Session:
        session = open_session(session_id, expected)
        if session.mode != "turns":
            raise AppError("error.turns.not_turns", status_code=409)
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
        check_scene_size(len({*session.characters, *characters}))
        for character in set(characters) & session.character_exits.keys():
            if read_memories(project, session, character).analyzed_messages < session.character_exits[character]:
                raise AppError("error.scene.exit_memories_pending", status_code=409)
        for character in characters:
            project.read_card(session.cards, "characters", character)

    def narrate(
        claim: Claim, session_id: Slug, session: Session, history: Session, turn: Message,
        finish: Callable[[Session, str], None] | None = None, direction: str | None = None, *,
        author: Slug | None = None, leaving: bool = False,
    ) -> StreamingResponse:
        """Stream the reply to the turn after history, then update and save the scene.

        In a scene in turns, author is the NPC who plays the turn, leaving the scene in it when leaving is set;
        without author the narrator replies.
        The scene stays claimed until the reply ends; an error before the reply releases it at once.
        """
        try:
            settings = read_settings()
            language = settings.language
            text = partial(prompt_text, language=language)
            authors = project.scene_authors(history)
            present_from = None if author is None else history.character_starts[author]
            if author is not None:
                recorded = character_memories(project, history, author, settings)
                system = character_system(project, history, settings)
                request = character_turn(
                    project, history, author, recorded, settings.language, leaving=leaving,
                    verbosity=settings.verbosity,
                )
            else:
                recorded = recorded_state(project, history, settings)
                system = scene_prompt(
                    project, history, recorded, settings, entering=turn.character_intros, leaving=turn.character_outros,
                )
                request = text("turns.narrator") if turn.turn_request else ""
                if authors is not None:
                    # Those entering play right after this reply; only those leaving act in it.
                    player = [authors[PLAYER_SEAT]] if history.player_in_scene else []
                    system += "\n\n" + narrator_turns_section(project, language, [
                        *player,
                        *(authors[character] for character in history.present_characters()
                          if character not in turn.character_outros),
                    ])
            if turn.character_outros:
                names = [project.npc_name(history, character) for character in turn.character_outros]
                system += f"\n\n{text('exit.heading')}\n{group_instructions(language, 'exit', names, turns=authors is not None)}"
            elif turn.character_intros:
                names = [project.npc_name(history, character) for character in turn.character_intros]
                if authors is not None:
                    immediate = turn.opening_pass and not turn.turn_request
                    instructions = " ".join([
                        text("turn_entrance.now" if immediate else "turn_entrance.after", names=names_text(language, names)),
                        group_instructions(language, "turn_entrance", names),
                    ])
                else:
                    prompt = "entrance" if turn.opening_pass else "entrance_after_player"
                    instructions = group_instructions(language, prompt, names)
                system += f"\n\n{text('entrance.heading')}\n{instructions}"
            elif turn.opening_pass and not turn.turn_request:
                system += f"\n\n{text('pass_turn.heading')}\n{prompt_rules('pass_turn', language)}"
                if turn.direction:
                    system += "\n" + text("pass_turn.direction", direction=turn.direction)
            elif turn.out_of_game:
                system += f"\n\n{text('out_of_game.heading')}\n{prompt_rules('out_of_game', language, tag=out_of_game_tag(language))}"
            if direction:
                system += "\n\n" + text("regenerate.direction", direction=direction)
            if authors is None:
                content = model_content(turn, language)
            elif turn.turn_request:
                content = request
            else:
                content = "\n\n".join(part for part in (turn_content(turn, authors, language)[1], request) if part)
            if turn.out_of_game:
                content += "\n\n" + text("out_of_game.reminder")
            elif author is None and settings.verbosity != "balanced":
                # The length rules sit far up in a long prompt: models follow a reminder at the end better.
                reminder = text(f"length.reminder.narrator.{settings.verbosity}")
                if content:
                    content += "\n\n" + reminder
                else:
                    system += "\n\n" + reminder
            if needs_compaction(system, history, content, settings, authors, present_from):
                consolidate_scene(project, provider_factory, session_id, settings, len(history.messages))
            summary_log = partial(record_summary, project, session_id) if settings.memory_data_collection else None
            prepared = prepare_turn(
                system, history, content, settings, provider_factory, recorded, summary_log, authors, present_from,
            )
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
                    session.remove_character(character, len(session.messages))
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
                    require_complete=bool(turn.character_intros or turn.character_outros or leaving),
                )
            finally:
                end_turn(claim, session_id)

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @router.post("/api/sessions/{session_id}/turn")
    def play_turn(session_id: Slug, turn: PlayerTurn) -> StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, turn.expected_message_count)
            if session.mode == "turns":
                # In a scene in turns the input box sends its turns to the turn routes; only out of game comes here.
                if not turn.out_of_game:
                    raise AppError("error.turns.use_turn_routes", status_code=409)
                if session.messages and session.messages[-1].role != "assistant":
                    raise AppError("error.turns.awaiting_narrator", status_code=409)
            if turn.pass_turn and (not session.messages or session.messages[-1].role != "assistant"):
                raise AppError("error.turn.pass_unavailable", status_code=409)
            if turn.character_intros:
                validate_entrants(session, turn.character_intros)
        except BaseException:
            end_turn(claim, session_id)
            raise

        if turn.pass_turn:
            content = prompt_text("pass_turn.request", read_settings().language)
            message = Message(role="user", content=content, opening_pass=True, direction=turn.content)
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
            language = read_settings().language
            content = prompt_text("entrance.request", language, names=names_text(language, names))
        except BaseException:
            end_turn(claim, session_id)
            raise

        message = Message(
            role="user", content=content,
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
            if request.own_turn:
                if session.mode != "turns":
                    raise AppError("error.turns.not_turns", status_code=409)
                after_player = bool(session.messages) and session.messages[-1].role == "user"
                turn = session.messages[-1] if after_player else Message(
                    role="user", content=prompt_text(
                        "turns.npc_leaves", read_settings().language, name=project.npc_name(session, character),
                    ),
                    opening_pass=True, turn_request=True,
                )
            elif request.message is not None:
                if (request.message >= len(session.messages) or session.messages[request.message].role != "assistant"
                        or request.message < session.character_starts[character]):
                    raise AppError("error.scene.character_exit_invalid", status_code=422)
                session.remove_character(character, request.message + 1)
                session.updated_at = datetime.now(UTC)
                project.save(session)
                end_turn(claim, session_id)
                return session
            elif not session.messages or session.messages[-1].role != "assistant":
                raise AppError("error.scene.awaiting_reply", status_code=422)
            exit_request = prompt_text(
                "exit.request", read_settings().language, name=project.npc_name(session, character),
            )
        except BaseException:
            end_turn(claim, session_id)
            raise

        if request.own_turn:
            history = session.model_copy(update={"messages": session.messages[:-1]}) if after_player else session

            def leave(scene: Session, text: str) -> None:
                if not after_player:
                    if scene.messages:
                        scene.messages[-1].drop_variants()
                    scene.messages.append(turn)
                scene.messages.append(Message(role="assistant", content=split_marker(text)[0], author=character))
                # The reply is the last message the NPC lives; the turn moves on only if it was theirs.
                scene.remove_character(character, len(scene.messages))

            return narrate(claim, session_id, session, history, turn, leave, author=character, leaving=True)

        message = Message(
            role="user", content=exit_request,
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
        author = session.messages[-1].author
        # An NPC turn in which the NPC left the scene, its exit recorded on that reply.
        leaving = author is not None and session.character_exits.get(author) == len(session.messages)

        def finish(scene: Session, text: str) -> None:
            reply = scene.messages[-1]
            text, marker = split_marker(text) if author else (text, None)
            passed = marker == "pass" and not leaving
            if scene.messages[-2].opening_pass != message.opening_pass:
                reply.content = text
                reply.passed = passed
                reply.drop_variants()
            else:
                add_variant(reply, text, request.direction or "", passed)
            scene.messages[-2] = message
            if marker == "leave" and not leaving:
                scene.remove_character(author, len(scene.messages))

        return narrate(
            claim, session_id, session, history, message, finish, request.direction, author=author, leaving=leaving,
        )

    @router.post("/api/sessions/{session_id}/turns/play")
    def play_scene_turn(session_id: Slug, request: TurnPlay) -> StreamingResponse:
        """Play the turn of the narrator or of the NPC whose turn it is, or call the narrator now."""
        claim = scene_turn(session_id)
        try:
            session = turns_session(session_id, request.expected_message_count)
            if request.narrator:
                session.call_narrator()
            seat = session.current_seat()
            if seat == PLAYER_SEAT:
                raise AppError("error.turns.player_turn", status_code=409)
            if request.character_intros:
                if seat != NARRATOR_SEAT:
                    raise AppError("error.turns.entrance_needs_narrator", status_code=409)
                validate_entrants(session, request.character_intros)
            author = None if seat == NARRATOR_SEAT else seat
            # After the player's message the turn answers it; otherwise a hidden request opens the turn.
            after_player = bool(session.messages) and session.messages[-1].role == "user"
            if after_player:
                turn = session.messages[-1].model_copy(update={"character_intros": request.character_intros})
            else:
                language = read_settings().language
                content = (
                    prompt_text("turns.npc_turn", language, name=project.npc_name(session, author)) if author
                    else prompt_text("turns.narrator", language)
                )
                turn = Message(
                    role="user", content=content,
                    opening_pass=True, turn_request=True, character_intros=request.character_intros,
                )
        except BaseException:
            end_turn(claim, session_id)
            raise
        reply_at = len(session.messages) if after_player else len(session.messages) + 1
        for character in reversed(request.character_intros):
            # The newcomers play right after the narrator's turn that brings them in.
            session.add_character(character, reply_at, after_current=True)
        history = session.model_copy(update={"messages": session.messages[:-1]}) if after_player else session

        def finish(scene: Session, text: str) -> None:
            if after_player:
                scene.messages[-1] = turn
            else:
                if scene.messages:
                    scene.messages[-1].drop_variants()
                scene.messages.append(turn)
            text, marker = split_marker(text) if author else (text, None)
            reply = Message(role="assistant", content=text, author=author, passed=marker == "pass")
            if request.direction:
                reply.variants, reply.variant_directions = [text], [request.direction]
            scene.messages.append(reply)
            scene.next_turn(after=seat)
            if marker == "leave":
                # The character left on their own: the reply is the last message they live in the scene.
                scene.remove_character(author, len(scene.messages))

        return narrate(claim, session_id, session, history, turn, finish, request.direction, author=author)

    @router.post("/api/sessions/{session_id}/turns/move")
    def move_scene_turn(session_id: Slug, request: TurnMove) -> Session:
        """Skip the current turn, bring the player's turn forward, or pass the player's turn, with no message."""
        with scene_turn(session_id):
            session = turns_session(session_id, request.expected_message_count)
            players_turn = session.current_seat() == PLAYER_SEAT
            if players_turn != (request.action == "pass"):
                raise AppError("error.turns.player_turn" if players_turn else "error.turns.not_player_turn", status_code=409)
            if request.action == "take":
                session.take_turn()
            elif request.action == "pass" and not session.player_in_scene:
                # Passing before the first message gives up the entrance: the player character stays out of the scene.
                session.leave_turns(PLAYER_SEAT)
            else:
                session.next_turn()
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    @router.post("/api/sessions/{session_id}/turns/player")
    def play_player_turn(session_id: Slug, request: PlayerMessage) -> Session:
        """Record the player's turn; the reply comes with the turns that follow."""
        with scene_turn(session_id):
            session = turns_session(session_id, request.expected_message_count)
            if session.current_seat() != PLAYER_SEAT:
                raise AppError("error.turns.not_player_turn", status_code=409)
            if session.messages and session.messages[-1].role != "assistant":
                raise AppError("error.turns.awaiting_narrator", status_code=409)
            if session.messages:
                session.messages[-1].drop_variants()
            if not session.player_in_scene:
                session.player_start = len(session.messages)
            session.messages.append(Message(role="user", content=request.content))
            session.next_turn()
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    @router.post("/api/sessions/{session_id}/stop", status_code=status.HTTP_204_NO_CONTENT)
    def stop_reply(session_id: Slug) -> None:
        if CLAIMS.holds(("scene", session_id)):
            stop_requests.add(session_id)

    @router.get("/api/sessions/{session_id}/last-turn")
    def last_turn(session_id: Slug) -> LastTurn:
        session = project.read(session_id)
        reason = last_turn_lock(project, session)
        delete_reason = deletion_lock(project, session)
        language = current_language()
        return LastTurn(
            editable=reason is None, reason=translate(language, reason) if reason else None,
            deletable=delete_reason is None, delete_reason=translate(language, delete_reason) if delete_reason else None,
        )

    @router.post("/api/sessions/{session_id}/last-message/delete")
    def delete_last_message(session_id: Slug, request: MessageDeletion) -> Session:
        """Remove the last message from the scene, with the hidden request or question that goes with it."""
        with scene_turn(session_id):
            session = open_session(session_id, request.expected_message_count)
            if reason := deletion_lock(project, session):
                raise AppError(reason, status_code=409)
            delete_last(session)
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    @router.put("/api/sessions/{session_id}/variant")
    def choose_variant(session_id: Slug, choice: VariantChoice) -> Session:
        with scene_turn(session_id):
            session = editable_session(session_id, choice.expected_message_count)
            reply = session.messages[-1]
            if choice.index >= len(reply.variants):
                raise AppError("error.reply.variant_not_found", status_code=404)
            selected = reply.variants[choice.index]
            if reply.variant_passes:
                reply.passed = reply.variant_passes[choice.index]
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
