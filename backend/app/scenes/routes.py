from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import partial
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, status
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.campaign.checkpoints import prune_autosaves, save_checkpoint
from app.campaign.scene_removal import reset_scene_analyses, trash_open_scene
from app.core.models import (
    NARRATOR_SEAT,
    CharacterNotes,
    Message,
    MessageIndex,
    PlayedSeat,
    SceneDirection,
    SceneSelection,
    Session,
    SessionSummary,
    Slug,
    check_scene_size,
    scene_character,
)
from app.core.prompts import names_text, prompt_rules, prompt_text
from app.core.storage import Project, slugify
from app.core.tasks import CLAIMS, Claim, campaign_change
from app.i18n import AppError, translate
from app.llm.provider import ChatProvider, ChatResult, GameProfile, Settings, stream_chat
from app.llm.settings_api import interface_language
from app.llm.tokens import estimate_tokens, text_tokens
from app.llm.turn_log import append_turn_log, write_turn_prompt
from app.memories.archive import read_memories
from app.scenes.context import (
    ContextUsage,
    context_usage,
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
from app.scenes.transcript import scene_markdown
from app.scenes.turns import (
    character_memories,
    character_system,
    character_turn,
    narrator_turns_section,
    split_marker,
)


MessageCount = MessageIndex
TurnText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class OutOfGameTurn(BaseModel):
    """A question or remark of the player to the narrator, outside the story."""

    content: TurnText
    expected_message_count: MessageCount | None = None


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
    # The player's direction for the new version.
    direction: TurnText | None = None


class SceneCharacters(BaseModel):
    characters: Annotated[list[Slug], Field(min_length=1)]
    expected_message_count: MessageCount
    # The message from which the NPCs were already present; without it they enter now.
    start: MessageIndex | None = None
    expected_start_content: str | None = None
    # The NPC tells its own entrance in the first person, in a turn of its own.
    own_turn: bool = False

    @model_validator(mode="after")
    def check_characters(self) -> "SceneCharacters":
        if len(set(self.characters)) != len(self.characters):
            raise ValueError("Ogni PNG può comparire una sola volta.")
        if self.own_turn and (self.start is not None or len(self.characters) != 1):
            raise ValueError("Un PNG racconta da solo il proprio ingresso, adesso.")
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
    # The seat played, handed to its model for this turn only.
    release: bool = False

    @model_validator(mode="after")
    def check_intros(self) -> "TurnPlay":
        if len(set(self.character_intros)) != len(self.character_intros):
            raise ValueError("Ogni PNG può comparire una sola volta.")
        return self


class SceneDirectionChange(BaseModel):
    expected_message_count: MessageCount
    direction: SceneDirection = ""


class TurnMove(BaseModel):
    expected_message_count: MessageCount
    action: Literal["skip", "take"]


class TurnMessage(BaseModel):
    expected_message_count: MessageCount
    # The seat whose turn the player writes: the one played, or another one interpreted.
    seat: PlayedSeat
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
        """Open a scene played by whom the campaign has chosen."""
        with campaign_change(selection.campaign):
            selection = selection.model_copy(update={"played": project.campaign(selection.campaign).played})
            session = project.create(selection, partial(adapt_opening, project, read_settings, provider_factory))
            save_checkpoint(project, session.id, "auto", "Inizio scena")
            prune_autosaves(project, project.campaign(selection.campaign))
            return session

    @router.delete("/api/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
    def remove_scene(session_id: Slug) -> None:
        trash_open_scene(project, session_id)

    @router.get("/api/sessions/{session_id}")
    def session_info(session_id: Slug) -> Session:
        return project.read(session_id)

    @router.get("/api/sessions/{session_id}/export")
    def export_scene(session_id: Slug) -> Response:
        """The scene as a Markdown transcript to read, as a download."""
        session = project.read(session_id)
        name = slugify(project.scene_location_name(session)) or "scene"
        return Response(
            scene_markdown(project, session, current_language()), media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}-{session.id[:8]}.md"'},
        )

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

    def editable_session(session_id: Slug, expected: int) -> Session:
        session = open_session(session_id, expected)
        reason = last_turn_lock(project, session)
        if reason:
            raise AppError(reason, status_code=409)
        return session

    def refuse_narrator_played(session: Session) -> None:
        """Refuse a reply of the narrator's model in a scene where the player plays the narrator."""
        if session.played == NARRATOR_SEAT:
            raise AppError("error.turns.narrator_played", status_code=409)

    def turn_request(session: Session, author: Slug | None, intros: list[Slug] | None = None) -> Message:
        """The hidden request that opens the turn of an NPC, or of the narrator without author."""
        language = read_settings().language
        content = (
            prompt_text("turns.npc_turn", language, name=project.npc_name(session, author)) if author
            else prompt_text("turns.narrator", language)
        )
        return Message(
            role="user", content=content, opening_pass=True, turn_request=True, character_intros=intros or [],
        )

    def validate_entrants(session: Session, characters: list[Slug]) -> None:
        if set(characters) & set(session.present_characters()):
            raise AppError("error.scene.character_already_present", status_code=409)
        check_scene_size(len({*session.characters, *characters}))
        for character in set(characters) & session.character_exits.keys():
            if read_memories(project, session, character).analyzed_messages < session.character_exits[character]:
                raise AppError("error.scene.exit_memories_pending", status_code=409)
        for character in characters:
            project.read_card(session.cards, character)

    def narrate(
        claim: Claim, session_id: Slug, session: Session, history: Session, turn: Message,
        finish: Callable[[Session, str], None] | None = None, direction: str | None = None, *,
        author: Slug | None = None, leaving: bool = False, entering: bool = False,
    ) -> StreamingResponse:
        """Stream the reply to the turn after history, then update and save the scene.

        In a scene in turns, author is the NPC who plays the turn, leaving the scene in it when leaving is set and
        entering it when entering is set; without author the narrator replies.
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
                    project, history, author, recorded, settings.language, leaving=leaving, entering=entering,
                    verbosity=settings.verbosity,
                )
            else:
                recorded = recorded_state(project, history, settings)
                system = scene_prompt(
                    project, history, recorded, settings, entering=turn.character_intros, leaving=turn.character_outros,
                )
                request = text("turns.narrator") if turn.turn_request else ""
                # Those entering play right after this reply; only those leaving act in it.
                system += "\n\n" + narrator_turns_section(project, language, [
                    authors[character] for character in history.present_characters()
                    if character not in turn.character_outros
                ])
            if turn.character_outros:
                names = [project.npc_name(history, character) for character in turn.character_outros]
                system += f"\n\n{text('exit.heading')}\n{group_instructions(language, 'exit', names)}"
            elif turn.character_intros:
                names = [project.npc_name(history, character) for character in turn.character_intros]
                immediate = turn.opening_pass and not turn.turn_request
                instructions = " ".join([
                    text("turn_entrance.now" if immediate else "turn_entrance.after", names=names_text(language, names)),
                    group_instructions(language, "turn_entrance", names),
                ])
                system += f"\n\n{text('entrance.heading')}\n{instructions}"
            elif turn.out_of_game:
                system += f"\n\n{text('out_of_game.heading')}\n{prompt_rules('out_of_game', language, tag=out_of_game_tag(language))}"
            if turn.turn_request:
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
            # Small models follow a direction only when it closes the last message; the turn's own comes last.
            directions = [
                *([text("scene.direction", direction=history.scene_direction)]
                  if history.scene_direction and not turn.out_of_game else []),
                *([text("regenerate.direction", direction=direction)] if direction else []),
            ]
            content = "\n\n".join(part for part in (content, *directions) if part)
            if needs_compaction(system, history, content, settings, authors, present_from):
                consolidate_scene(project, provider_factory, session_id, settings, len(history.messages))
            summary_log = partial(record_summary, project, session_id) if settings.memory_data_collection else None
            prepared = prepare_turn(
                system, history, content, settings, provider_factory, authors, recorded, summary_log, present_from,
            )
            pieces = stream_chat(provider_factory(settings.game), prepared.messages)
            started = monotonic()
            # The estimated tokens of each part of the prompt; the transcript is whatever the rest leaves.
            parts = {"rules": text_tokens(system), "memories": text_tokens(recorded), "turn": text_tokens(content)}
            parts["transcript"] = max(0, estimate_tokens(prepared.messages) - parts["rules"] - parts["turn"])
        except BaseException:
            end_turn(claim, session_id)
            raise

        def save(text: str, result: ChatResult | None) -> Session:
            prompt_tokens = result.prompt_tokens if result else None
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
            record = {
                "time": datetime.now(UTC).isoformat(timespec="seconds"), "session": session_id, "seat": author or NARRATOR_SEAT,
                "model": settings.game.model, "seconds": round(monotonic() - started, 1), "estimated": parts,
                "prompt_tokens": prompt_tokens, "reply_tokens": text_tokens(text), "usage": result.usage if result else {},
            }
            prompt = write_turn_prompt(project, record, prepared.messages, text)
            append_turn_log(project, {**record, "prompt": prompt.relative_to(project.root).as_posix()})
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

        def lines() -> Iterator[str]:
            try:
                yield from reply_events(
                    pieces, lambda: session_id in stop_requests, save, settings.language,
                    require_complete=bool(turn.character_intros or turn.character_outros or leaving or entering),
                )
            finally:
                end_turn(claim, session_id)

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    @router.post("/api/sessions/{session_id}/out-of-game")
    def ask_out_of_game(session_id: Slug, turn: OutOfGameTurn) -> StreamingResponse:
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, turn.expected_message_count)
            refuse_narrator_played(session)
        except BaseException:
            end_turn(claim, session_id)
            raise
        return narrate(claim, session_id, session, session, Message(role="user", content=turn.content, out_of_game=True))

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
            language = read_settings().language
            if request.own_turn:
                character = request.characters[0]
                content = prompt_text("turns.npc_enters", language, name=project.npc_name(session, character))
            else:
                refuse_narrator_played(session)
                names = [project.npc_name(session, character) for character in request.characters]
                content = prompt_text("entrance.request", language, names=names_text(language, names))
        except BaseException:
            end_turn(claim, session_id)
            raise

        if request.own_turn:
            turn = Message(role="user", content=content, opening_pass=True, turn_request=True)
            # The newcomer is present from their own reply, and whoever plays now keeps the turn.
            session.add_character(character, len(session.messages) + 1, after_current=True)

            def enter(scene: Session, text: str) -> None:
                if scene.messages:
                    scene.messages[-1].drop_variants()
                scene.messages.extend((turn, Message(role="assistant", content=split_marker(text)[0], author=character)))

            return narrate(claim, session_id, session, session, turn, enter, author=character, entering=True)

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
                turn = Message(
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
            else:
                refuse_narrator_played(session)
            exit_request = prompt_text(
                "exit.request", read_settings().language, name=project.npc_name(session, character),
            )
        except BaseException:
            end_turn(claim, session_id)
            raise

        if request.own_turn:

            def leave(scene: Session, text: str) -> None:
                if scene.messages:
                    scene.messages[-1].drop_variants()
                scene.messages.append(turn)
                scene.messages.append(Message(role="assistant", content=split_marker(text)[0], author=character))
                # The reply is the last message the NPC lives; the turn moves on only if it was theirs.
                scene.remove_character(character, len(scene.messages))

            return narrate(claim, session_id, session, session, turn, leave, author=character, leaving=True)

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
            if session.messages[-1].written:
                raise AppError("error.turns.written", status_code=409)
            message = session.messages[-2]
        except BaseException:
            claim.release()
            raise
        history = session.model_copy(update={"messages": session.messages[:-2]})
        author = session.messages[-1].author
        # An NPC turn in which the NPC left the scene, its exit recorded on that reply, or entered it.
        leaving = author is not None and session.character_exits.get(author) == len(session.messages)
        entering = author is not None and session.character_starts.get(author) == len(session.messages) - 1

        may_leave = project.campaign(session.campaign).characters_may_leave

        def finish(scene: Session, text: str) -> None:
            text, marker = split_marker(text) if author else (text, None)
            add_variant(scene.messages[-1], text, request.direction or "", marker == "pass" and not (leaving or entering))
            if marker == "leave" and may_leave and not (leaving or entering):
                scene.remove_character(author, len(scene.messages))

        return narrate(
            claim, session_id, session, history, message, finish, request.direction, author=author, leaving=leaving,
            entering=entering,
        )

    @router.post("/api/sessions/{session_id}/analyses/reset")
    def reset_analyses(session_id: Slug) -> Session:
        """Discard the pending memory and world proposals of the scene, to propose them again."""
        reset_scene_analyses(project, session_id)
        return project.read(session_id)

    @router.put("/api/sessions/{session_id}/direction")
    def set_scene_direction(session_id: Slug, request: SceneDirectionChange) -> Session:
        """Set or clear the direction that every following turn of the scene receives."""
        with scene_turn(session_id):
            session = open_session(session_id, request.expected_message_count)
            session.scene_direction = request.direction
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    @router.post("/api/sessions/{session_id}/opening/regenerate")
    def regenerate_opening(session_id: Slug, request: Regeneration) -> Session:
        """A new version of the narrator's opening, alone in the scene, from what the first one adapted."""
        with scene_turn(session_id):
            session = editable_session(session_id, request.expected_message_count)
            opening = session.messages[0]
            if len(session.messages) != 1 or opening.written or session.opening_notes is None:
                raise AppError("error.opening.not_regenerable", status_code=409)
            notes = session.opening_notes
            direction = request.direction or ""
            add_variant(opening, adapt_opening(
                project, read_settings, provider_factory, session, notes.location, notes.actions, direction=direction,
                scene_direction=session.scene_direction,
            ), direction)
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    @router.post("/api/sessions/{session_id}/turns/play")
    def play_scene_turn(session_id: Slug, request: TurnPlay) -> StreamingResponse:
        """Play the turn of the narrator or of the NPC whose turn it is, or call the narrator now; with release, the turn
        of the seat played, by its model."""
        claim = scene_turn(session_id)
        try:
            session = open_session(session_id, request.expected_message_count)
            if request.narrator:
                session.call_narrator()
            seat = session.current_seat()
            if request.release:
                if seat is None or seat != session.played:
                    raise AppError("error.turns.seat_changed", status_code=409)
                if seat == NARRATOR_SEAT and not session.messages:
                    raise AppError("error.turns.opening_needed", status_code=409)
            elif seat == session.played:
                raise AppError("error.turns.player_turn", status_code=409)
            if request.character_intros:
                if seat != NARRATOR_SEAT:
                    raise AppError("error.turns.entrance_needs_narrator", status_code=409)
                validate_entrants(session, request.character_intros)
            author = None if seat == NARRATOR_SEAT else seat
            turn = turn_request(session, author, request.character_intros)
        except BaseException:
            end_turn(claim, session_id)
            raise
        for character in reversed(request.character_intros):
            # The newcomers play right after the narrator's turn that brings them in.
            session.add_character(character, len(session.messages) + 1, after_current=True)

        may_leave = project.campaign(session.campaign).characters_may_leave

        def finish(scene: Session, text: str) -> None:
            if scene.messages:
                scene.messages[-1].drop_variants()
            scene.messages.append(turn)
            text, marker = split_marker(text) if author else (text, None)
            reply = Message(role="assistant", content=text, author=author, passed=marker == "pass")
            if request.direction:
                reply.variants, reply.variant_directions = [text], [request.direction]
            scene.messages.append(reply)
            scene.next_turn(after=seat)
            if marker == "leave" and may_leave:
                # The character left on their own: the reply is the last message they live in the scene.
                scene.remove_character(author, len(scene.messages))

        return narrate(claim, session_id, session, session, turn, finish, request.direction, author=author)

    @router.post("/api/sessions/{session_id}/turns/move")
    def move_scene_turn(session_id: Slug, request: TurnMove) -> Session:
        """Skip the current turn with no message, or bring the turn of the character played forward."""
        with scene_turn(session_id):
            session = open_session(session_id, request.expected_message_count)
            if request.action == "take":
                if session.played is None or session.current_seat() == session.played:
                    raise AppError("error.turns.player_turn", status_code=409)
                session.take_turn()
            else:
                if session.played == NARRATOR_SEAT and not session.messages:
                    raise AppError("error.turns.opening_needed", status_code=409)
                session.skip_turn()
            session.updated_at = datetime.now(UTC)
            project.save(session)
            return session

    @router.post("/api/sessions/{session_id}/turns/write")
    def write_turn(session_id: Slug, request: TurnMessage) -> Session:
        """Record the turn the player writes for the seat whose turn it is: the one played, or another one interpreted.

        The turn is saved as a generated one, its hidden request and reply, so that every model reads it the same. In an
        empty scene the narrator played writes the opening alone; the character played, not in the scene, enters with
        this turn.
        """
        with scene_turn(session_id):
            session = open_session(session_id, request.expected_message_count)
            seat = session.current_seat()
            if seat is None or seat != request.seat:
                raise AppError("error.turns.seat_changed", status_code=409)
            if not session.messages and seat != session.played:
                raise AppError("error.turns.opening_needed", status_code=409)
            author = None if seat == NARRATOR_SEAT else seat
            if session.messages:
                session.messages[-1].drop_variants()
                session.messages.append(turn_request(session, author))
            if author is not None and author not in session.present_characters():
                session.add_character(author, len(session.messages), after_current=True)
            session.messages.append(Message(role="assistant", content=request.content, author=author, written=True))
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
